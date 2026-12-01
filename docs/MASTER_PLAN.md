# Agent Harness - Master Plan

Product Runtime START/STOP update: the Product UI and API use the existing controller, with
Fixed fake as the default and explicit confirmation for Codex live. The browser retains the exact
command and selection for retries. Offline checks do not establish live behavior or M2 acceptance.

Product recovery workflow update (2026-11-28): current-Run execution detail exposes each displayed
Attempt ID. The Product Task detail and API now offer stopped-owner reconciliation for one exact
Run and Attempt, with a reason and confirmation. The Run is rechecked under the owner lock before
mutation; existing process-bound checks remain in force. Effects stay UNKNOWN and the Task remains
RECOVERING.

Receipt update (2026-11-28): the observed Codex CLI version is retained on invocation receipts on
develop, with offline fake-server coverage. Section 390 describes the earlier uncommitted state.

Recovery update (2026-11-28): abandoned process-bound recovery uses the retained and current boot
IDs to validate a remounted user runtime directory and re-attest the user-manager ControlGroup root.
Same-boot or unknown-boot runtime device changes, same-boot manager inode changes, and changed
durable capsule identities remain refusals. Focused offline tests cover recovery entry and retained
process-use proof replay. M2 remains open.

Current status (2026-11-30; planning baseline `develop` at `21f2430`, refreshed through section 414): M1 is accepted as an offline fake-provider milestone. M2 remains open. Section 388 records the M2-A1 evidence inventory; the candidate is not accepted. Section 389 records one authorized Codex Work turn on a disposable repo, including a post-exit `trust_level` write; it does not verify isolation or accept M2. Section 390 records that the observed CLI version is now retained on the existing invocation receipt by commits `5703676` and `29b1329`; fake-server tests cover this audit field, without a live process. Section 391 records that a buffered configWarning is a warning payload, not a foreign config layer, and does not refuse the turn. Sections 371-387 record owner-authorized live Tasks, recovery, Product UI workflows and local profile retirement; those results do not establish complete live isolation or accept M2. Sections 392-396 record owner-authorized generation 34 recovery and the generation 35 live owner; the result does not establish complete recovery or M2 acceptance. The 2026-11-28 offline changes add reboot-aware process-bound recovery (`33d6049`), exact Attempt IDs in recovery detail (`1a70ffc`), explicit Product Runtime START/STOP controls (`4f632d1`), non-fatal Codex warning coverage (`51f3745`), pinned device-auth source research (`eec5ccc`), exact Run-bound UNKNOWN Attempt reconciliation (`0357040`), installed-wheel offline fake-profile-switch coverage (`1137562`), and due-quota-wait profile and Role recheck coverage (`e62e656`, `7738714`), followed by pinned profile drift, lost-wait-index and observation-error owner cases (`d1ee3e2`, `0af4726`, `a9f627b`), UNKNOWN/reset-hint checks (`78f1e74`), and due-wait cancellation (`022cc3f`), plus active-turn cancellation through real user-systemd scopes with the fake AppServer (`aca6f91`). Fixed fake is the Runtime UI default; live Codex requires a separate explicit confirmation and may dispatch queued Tasks. Sections 410-413 add the Product submission context preview, offline exact-stop race recovery, corrected Product overview Runtime control copy, and installed-wheel fake-owner timeout evidence through real user-systemd scopes. The timeout scenario retries the same pending START after its five-second observation expires, then verifies the fake AppServer timeout, process termination, scope disappearance, and STOP/restart. These offline changes and earlier live runs do not establish complete live isolation, billing enforcement, process-tree cancellation on a live provider, automatic profile switching in a live run, or final M2 acceptance. The owner deferred further UI redesign on 2026-11-27 while prioritizing M2 functionality; existing UI remains usable. Connections exposes confirmed local Codex profile removal with distinct REMOVED/INCOMPLETE feedback and retry guidance. Remote account/session revocation remains unsupported. Paid use is prohibited and credit use remains disabled. Keep live isolation evidence, automatic live profile switching, complete recovery and M2 acceptance open. M3-M7 are planned; M3 starts only after explicit M2 exit, and M7 migration is conditional on measured need.

Owner decision update (2026-11-30): live checks needed for M2 are authorized within ordinary
subscription quota and current Product limits. Paid use, purchased credits, top-up, and paid fallback
are prohibited. The authorization applies to named M2 criteria, one live Task at a time, using
existing approved PRODUCT Roles and profiles. This supersedes the verify-only action limit recorded
on 2026-11-28; it does not override Product safety gates or the separate Runtime UI confirmation.
See [M2 live-admission boundary](M2_LIVE_ADMISSION.md#current-boundary).

Historical status (2026-11-12; planning baseline `afe3563`): M1 is accepted as an offline fake-provider milestone. M2 remained open. Accepted offline evidence at that date included Product owner infrastructure, fixed-fake P3 recovery/STOP slices, S1a auth-file metadata preflight, S1b refusal of unsupported credential references, the Task-side P2b-2q owner-mediated Codex adapter, the P2b-2v generation-derived adapter route through ProductRunner and the owner coordinator against the repository fake AppServer, and one installed fixed-fake owner/API/review closure path (section 315). The private P2 composition then spanned parent START registration, fixed child bootstrap, pre-recovery/pre-claim validation, generation launch, active cleanup and abandoned recovery; installed-wheel evidence included one active Task STOP/recovery path and unknown profile-inventory refusal/retry (sections 222-224). Ordinary Product startup remained `FIXED_FAKE_V1`. Full P2/P3 acceptance, production Codex selection after S1/S2, integrated resume/profile switching, live admission, complete Product Task/UI workflows, individually agreed Roles and final M2 acceptance were open. M3-M7 were planned; M3 starts only after explicit M2 exit, and M7 migration is conditional on measured need.

Current execution maps: [remaining M2](M2_DELIVERY_PLAN.md) and [M3-M7](POST_M2_DELIVERY_PLAN.md). These maps refine the backlog below without changing product requirements or accepting unimplemented behavior. Dated entries from section 11 onward preserve historical handoffs and evidence; their old next-step and quota status is not current operational authority.

The [specification](../Agent-Harness.md) defines the full product target. This plan defines delivery order and evidence. [Architecture Decisions](ARCHITECTURE_DECISIONS.md) distinguishes accepted constraints from proposed mechanisms. [UI Design Brief](UI_DESIGN_BRIEF.md) defines the required visual direction. [AGENTS.md](../AGENTS.md) governs contributor behavior.

## 1. Delivery boundaries

Preparation on `main` is complete. Implementation proceeds in topic-branch worktrees based on `develop`, integrates into `develop`, and reaches `main` only through user-selected promotion. Remote pushes require explicit user authorization.

Every batch has one outcome, explicit dependencies, an owner, affected interfaces, and evidence. Independent batches can run in parallel with disjoint ownership. A dependency is not satisfied by a stub presented as production behavior. Keep a milestone open until its acceptance evidence exists.

Each product Role has its own collaborative development cycle with the user. Role names in the specification are examples. No bulk Role implementation is scheduled.

## 2. First-release candidate

The proposed first-release cut is the safe one-provider milestone, M2. Exact feature selection remains the user's decision. The rest of the platform roadmap does not automatically enter the first release or `main`.

The candidate includes:

- One configured project using the individually developed and accepted Developer and Reviewer/Tester Roles, one verified provider and its configured account profiles.
- Automatic resume of interrupted and quota-waiting work and automatic switching between that provider's profiles. These are core requirements; the earlier plan wrongly deferred them to M3 (corrected with the user on 2026-11-03).
- A considered neumorphic interface, light/dark themes, convenient navigation, project configuration, and an effective-context preview.
- Separate Control Plane and Runtime lifecycle; task submission, status, validated results, cancellation, and a visible reason for waiting or failure.
- SQLite configuration/task persistence, restart reconciliation, bounded execution, provider isolation, action authorization, secret handling, and Spending Guard.
- Honest handling of unsupported capability, unknown billing, stale quota data, and ambiguous external outcomes.

Advanced profile allocation, a second provider, delegated agents, integration catalogs, dynamic skills, extension factories, and distributed workers are subsequent increments. They must not be bundled into a release promotion merely because they are present on `develop`. Safety and recovery are part of the baseline.

## 3. Work-item contract

Before starting an implementation item, record its ID, objective, dependencies, owned files/worktree, acceptance criteria, and relevant failure scenarios. At completion, record the commit, actual checks/results, limitations, and review outcome. Update [README.md](../README.md) in the same change when the result affects its current status, essential constraints, setup, operation, or verification information. Keep evidence beside the relevant work item or in a linked report; do not create an undocumented alternative requirements source.

The tables below are a backlog, not a record of completed implementation. M0 experiments are separately scoped activities. Product-role design and visual review require the user's participation; safe infrastructure work may continue while their decisions are pending.

Use the current execution maps to select a remaining outcome, then record its implementation brief before dispatch:

| Field | Required content |
| --- | --- |
| Identity and state | Slice ID, objective, baseline commit; PLANNED, IN_PROGRESS, AWAITING_REVIEW, ACCEPTED, or BLOCKED with the actual dependency |
| Dependencies | Exact accepted prerequisite contracts/evidence; unresolved user choices or authorization kept separate |
| Ownership | Named implementation owner, topic branch/worktree, exact allowed files and shared-interface owners |
| Result | Observable behavior and explicit exclusions; no stub or proposal counted as implementation |
| Verification | Relevant normal/failure cases, exact commands and environmental prerequisites; required independent review |
| Closure | Source commit, actual check results, review verdict, remaining limitations, and updated map/README |

A broad map card may be split into consecutive contract, implementation and acceptance briefs. Do not treat the entire card as one unbounded worker assignment. Follow the current delegation policy for model routing; historical reviewer names in old design tables do not override it.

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

1. Discuss purpose, boundaries, prohibited behavior and what the Role must ask the user.
2. Draft one Role specification, including inputs/outputs, base instructions, tools/permissions, skill requirements, delegation rules if any, and resource limits.
3. Implement only that Role on its own topic branch/worktree using existing contracts.
4. The user approves the definition; record the accepted version before activation.

User decision 2026-11-03: no evaluation tasks, calibration projects or pre-activation behavior trials. The Harness is assembled from known components; Role behavior is refined through the user's real use once the Harness executes work, resumes it and switches accounts automatically.

User decision 2026-11-03: the first Roles are Developer and Reviewer/Tester. Each is agreed and implemented as its own change; the Reviewer/Tester independently checks the Developer's result and never edits it.

Suggested artifact: `docs/roles/<role-id>.md` linked to its source-defined version. The Role definition and implementation must remain independently reviewable. Development-session worker/critic instructions are not a starting product Role definition.

The accepted Developer Role gates the first real user task in M2. Future Roles do not gate unrelated infrastructure work.

## 7. M2 - One real provider and the basic release candidate

Execution order, accepted foundations, ownership boundaries and closing evidence are in the [remaining M2 delivery plan](M2_DELIVERY_PLAN.md). All outcomes below still gate M2 exit.

| ID | Outcome | Dependency | Required evidence |
| --- | --- | --- | --- |
| M2-01 | First adapter with explicit Harness-owned profile/config and structured execution | M0-04, M1-03 | No ambient CLI-home/repository instructions, hooks, MCP, skills, sessions, credentials or billing configuration are loaded |
| M2-02 | Enforceable action authorization, Spending Guard and scoped approvals | M2-01, approved boundary contract | Denied tools/writes cannot bypass the boundary; unknown billing is blocked; revocation and changed action arguments invalidate permission |
| M2-03 | Real task path, bounded process execution, cancellation and diagnostics | M1-04/05, M2-01/02, R0 | A real Task with an accepted Role runs end to end through the real adapter with recorded artifacts; process-tree cancellation and timeout work |
| M2-04 | Crash/quota/auth/partial-effect handling with real adapter fixtures and scoped integration evidence | M0-05, M2-03 | No blind replay after an ambiguous effect; process identity checked before cleanup; observed quota exhaustion records a safe wait |
| M2-07 | Automatic resume of interrupted and quota-waiting work | M2-04 | After an owner crash, restart or quota wait, work continues from the provider's resumable session or the last safe checkpoint; resume requires fresh availability evidence and rechecks current restrictions; an ambiguous external effect is never replayed blindly |
| M2-08 | Automatic switching between the provider's configured account profiles | M2-01, M2-04, M2-07 | Observed quota exhaustion moves eligible work to another profile with a fresh distinct availability observation; a switch never enables paid use; profiles sharing a bucket are not double-counted; no native-home linking |
| M2-09 | Developer -> Reviewer/Tester sequence | M2-03, accepted Developer and Reviewer/Tester Roles | A fixed sequence: Reviewer/Tester checks the Developer's result independently, and a REJECT returns its findings to the Developer within a bounded number of rounds |
| M2-10 | Account profile connection in the UI | M2-01, M2-05 tokens | The user adds, logs in, checks and removes a provider account profile from the UI; login runs the provider's supported flow in that profile's Harness-owned home with an empty environment; the screen shows login state and the latest read-only quota observation with provenance; each profile has an "allow credit use" switch, off by default (section 96); no credential is displayed, logged or copied |
| M2-05 | Finish first-release UI workflows and operating documentation | M1-06, M2-03/04/07/08/09 | Both themes, readable states, working navigation, known limitations, startup/stop/recovery instructions |
| M2-06 | User review of the minimal release candidate | All M2 items | Explicit component list, baseline commit, acceptance evidence and remaining limitations |

M2 exit: a working one-provider Harness can be demonstrated without unverified isolation or spending claims; it resumes interrupted and quota-waiting work and switches between the provider's account profiles automatically (core requirements, previously misplaced in M3). A provider that cannot satisfy isolation is unsupported; do not silently substitute a paid API or import native CLI configuration to pass the milestone.

First provider (lead proposal 2026-11-03, open to the user's override): Codex CLI. The initial profile targets include two Codex accounts (Codex Work and Codex Home, Agent-Harness.md section 9.1), which automatic switching requires, and its App Server exposes the read-only `account/rateLimits/read` observation already used for development quota checks. Prefer the provider's own sandbox, approval and session-resume mechanisms over Harness-built replacements, after M0-04 verifies them.

No milestone exit automatically merges or pushes into `main`. Keep the selected candidate commit identifiable on `develop`; prepare a promotion only when the user requests it.

## 8. Later increments on develop

The [M3-M7 delivery plan](POST_M2_DELIVERY_PLAN.md) refines these ordered milestones into contract, implementation and acceptance slices. All are planned; later interfaces remain proposals until reviewed.

| Milestone | Ordered work | Exit evidence |
| --- | --- | --- |
| M3 | Independently verify second adapter/profile isolation; add shared-profile/bucket accounting; then agent assignment/delegation and cross-provider quota switch/wait/resume | Atomic capacity claims, stale/unknown observation behavior, cancelled descendants, portable handoff, no session/config inheritance |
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
- Roles: the user approves each Role definition, recorded per Role; no evaluation tasks or calibration projects (user decision 2026-11-03) and no automatic approval of the next Role. Harness behavior (execution, resume, switching, isolation, spending) is still verified by tests and failure-path evidence.

Risky contracts need independent review. Add adversarial probes when a concrete failure hypothesis remains. Do not add a broad test suite for a reversible text edit or repeat passing checks without a changed risk.

## 10. Current delivery status

- M0-01 through M0-03, the M0-05 test-only recovery experiment and the M0-06 lifecycle design have accepted evidence. Provider feasibility and its remaining live isolation/billing claims remain tracked in M2; the M1 visual/UI review does not prove those claims.
- [M1 is accepted](M1_ACCEPTANCE.md), including fixture restart/cancellation, API and UI integration. It is offline and fake-provider-only. Do not reopen its completed slices from historical handoffs.
- M2 has accepted Product storage, runner/composition, fixed-fake owner/process infrastructure, mediated Developer controls and standalone Codex process-use recovery. The explicit `CODEX_PROCESS_BOUND_V1` Product Runtime path has run owner-authorized Developer and Reviewer/Tester Tasks; a direct adapter turn and later recovery observations are also recorded in sections 371-377, 389, 393 and 396. These establish selected live use, not complete isolation, billing enforcement, process containment or M2 acceptance.
- The Product Task/API/UI path, typed Task/Attempt recovery, Runtime START/STOP, stopped-owner UNKNOWN Attempt reconciliation and offline installed-wheel owner lifecycle are recorded through section 409. Installed-wheel fake AppServer coverage includes distinct-account profile switching from a retained checkpoint, shared-bucket refusal, disabled-profile, revoked-Role or pinned-profile-drift rechecks during a due quota wait, fresh availability after a lost wait index, retry backoff after UNKNOWN/error observations, fresh recheck despite a future reset hint, and cancellation of a due quota-wait Task without new Attempt, invocation or process-use records. One host-gated installed-wheel fake-owner case also verifies active-turn cancellation through real user-systemd scopes. Full P3 containment and recovery acceptance, real-provider cancellation, live automatic profile switching and end-to-end continuation after quota wait or restart remain open. See [M2-P1 through M2-P3](M2_DELIVERY_PLAN.md#ordered-work-cards); check newer source/evidence and active ownership before assignment.
- Developer v1 and Reviewer/Tester v1 are approved and active in the local Product catalog; owner-authorized live Tasks are recorded in sections 371-377. M2 live admission and S1/S2 remain open as evidence and acceptance gaps. The 2026-11-30 owner decision authorizes live checks needed for named M2 criteria within ordinary quota and current Product limits; paid use is prohibited. Account/profile workflow completion and M2 acceptance remain open. Existing Role boundaries and live-check limits still apply.
- M3-M6 remain later planned increments. M7 begins with measurements and can remain deferred; no storage/distribution rewrite is assumed. `develop` is the integration branch; `main` promotion and remote writes remain separately authorized.

The [M2 map](M2_DELIVERY_PLAN.md) and [post-M2 map](POST_M2_DELIVERY_PLAN.md) carry the actionable sequence. Accepted changes add dated evidence below and update the maps; planning edits alone do not advance implementation status.

## 11. Development handoff

- Current handoff 2026-10-29 at 15:34 UTC: development is quota-paused after supported read-only observation of 4 percent five-hour and 8 percent weekly remaining. All current work is preserved in clean topic checkpoints: R `914f3ba`, F1/A/F2 `6a62e90`, A `f064e75`, T `ee8d4c3`, U `9ceb4d3`. No unaccepted source is merged. The durable [progress and resume log](DEVELOPMENT_PROGRESS_2026_10_29.md) records actual checks, five open UI defects, R re-review and API integration gaps, evidence locations and exact next actions. M1 remains incomplete. Resume new work only after a fresh supported five-hour reading above 10 percent or explicit policy change.

- Historical handoff 2026-10-29 at 14:44 UTC: development resumed after a supported read-only Codex CLI `account/rateLimits/read` for `/home/sr/codex-home` reported 99 percent five-hour and 23 percent weekly remaining (300/10080-minute windows), without a model turn. No prior test or process is still running. Accepted UI shell and remaining-design decisions are retained. Existing unaccepted checkpoints are being resumed: R/e4c4 `ce434c9` (including the rejected e4c4 budget and test fixes), F1 `d680db9`, independent A review at `4db43ad`; T `cc6b0bc` remains pending. The accepted R parking scope is authoritative: interrupted prior-generation Tasks remain UNRESOLVED and are never re-executed, while Runtime can recover. Each source checkout has one lead Git owner and disjoint worker ownership. No slice is accepted from its WIP checkpoint; frozen verification and independent acceptance remain required.

- Historical handoff 2026-10-29 (Claude Code lead, quota pause): the user reported 7 percent five-hour quota remaining and asked to stop agents and save progress; the status-line reading before that was 60 percent five-hour and 92 percent weekly used. All agents were stopped; no agent is running. Completed and integrated in develop: [M1-06a UI shell](UI_SHELL.md) acceptance (`e41a2dd`) and the accepted [M1 remaining design](M1_REMAINING_DESIGN.md) (`514d6e2`), including the user decision that M1 recovery parks interrupted Tasks as unresolved (slice R). In-flight work, each committed as an unverified WIP checkpoint on its topic branch (not reviewed, not merged):
  - e4c4 candidate `3c7b7ba` (`feat/fixture-history-restart`, `../agent-harness-worktrees/fixture-history-restart-impl`): final acceptance REJECTED it (review notes at `/tmp/claude-1000/-home-sr-Projects-Workspace-agent-harness/89eccf79-fdf5-40a5-8985-b00ae9a72dd4/scratchpad/bb/review-restart-accept-1.md`, temporary). Blocking: RecoverAbandoned runs its repeated retained-history assessment inside the fixed 2 s `_ERROR_SECONDS` budget, so a dead RUNNING owner with more than a few retained originals is never recovered; also `test_fixture_restart.py:150` and three `claim_after_recovery` cases are load-flaky. Do not merge `3c7b7ba` alone; its fixes were assigned to slice R.
  - Slice R plus the e4c4 fixes: `ce434c9` on `feat/fixture-restart-parking` (`../agent-harness-worktrees/fixture-restart-parking`, base `3c7b7ba` + develop). Stopped before its full suite; whether the e4c4 budget fix was completed is unverified (fixture_owner.py still uses `_ERROR_SECONDS` at several call sites). Next: inspect the diff against the brief and the review items, finish the budget fix and flaky tests, focused checks, then one Opus final acceptance covering e4c4 + R + e4d.
  - Slice A fixture authoring: `4db43ad` on `feat/fixture-authoring`, complete per its worker (59 focused, 185 related tests, tools clean; full suite 1716 passed with 2 load-related failures of `test_crash_windows_leave_a_nonterminal_owner_and_later_start_is_never_claimed` that passed on isolated rerun). Not yet independently reviewed; merge only together with F2.
  - Slice F1 cancellation: `d680db9` on `feat/fixture-cancellation` (`../agent-harness-worktrees/fixture-cancellation`, base `3c7b7ba` + develop). Stopped while its full suite ran; focused results unknown. Next: rerun focused checks, finish, review (Opus, concurrency), then F2 in the same worktree after merging A.
  - Slice T JSON API: `cc6b0bc` on `feat/fixture-transport` (`../agent-harness-worktrees/fixture-transport`, base develop + A). Stopped with three mypy errors open; cancel route not wired (needs F1). Next: fix mypy, focused tests, merge F1/R when accepted, review (security and truthful projection).
  - Remaining after those: F2 scenario/policy consumption, U UI integration, M1 acceptance. Briefs used this session are temporary under the session scratchpad; the checked-in design is the durable authority.
  - Resume only after a fresh reading below 90 percent five-hour used; weekly usage is also near its limit.
- Previous handoff 2026-10-29: the user authorized completion of M1. Development resumed after supported read-only Codex CLI `account/rateLimits/read` for the current `/home/sr/codex-home` profile reported 97 percent five-hour and 38 percent weekly remaining (300/10080-minute windows), without a model turn. The clean e4c3c implementation candidate is `d784118` in `../agent-harness-worktrees/fixture-owner-dispatch-impl`, branch `feat/fixture-owner-dispatch`, based on `58f9ba2`; independent process/lifetime/authority acceptance and verification reproduction passed: 187 focused tests, 1656 frozen full-suite tests (736.39 seconds), locked tools/both mypy modes/build and source-external installed-child smoke with 47 exact pins. The e4c3c implementation is independently accepted; e4c4 restart/recovery protocol is next. Lead-owned status work is in `../agent-harness-worktrees/m1-completion`, branch `docs/m1-completion`. M1 completion order and boundaries are recorded below; `main` promotion and remote writes are not authorized by this objective.

### M1 completion target

The completion target is the M1 exit in section 5, including the fake-provider UI path. Completion requires evidence, not just completion of the underlying modules. The M2/live-provider work and product Role development are outside this objective.

| Order | Remaining outcome | Acceptance boundary |
| --- | --- | --- |
| 1 | e4c3c installed fixture dispatch | Accept the existing candidate against its protocol, including actual installed-child dispatch, complete drain and retained-history refusal; integrate only after independent review |
| 2 | e4c4 retained-history restart and abandoned-generation recovery | Define and independently review the exact protocol after e4c3c acceptance; implement and verify closure reuse, unresolved facts, dead-owner reconciliation and refusal paths |
| 3 | e4d fixture Runtime integration acceptance | Whole submission/discovery/dispatch/stop/restart path with exact configuration and verified artifacts; no product/live-provider claims |
| 4 | e5 submission/status transport and M1-05f Task cancellation | Review concrete transport/cancellation contracts first; preserve queued work, distinguish acknowledged cancellation from unresolved effects, and report never-dispatched attached Runs truthfully as unresolved. Slices, the restart parking amendment and limitations: [M1 remaining design](M1_REMAINING_DESIGN.md) |
| 5 | M0-07 visual review and M1-06 application | Prepare semantic tokens and representative light/dark screens for user review before substantial frontend work; implement configuration/context preview, task/result/cancel and truthful Runtime controls |
| 6 | M1 independent acceptance | Demonstrate submission, inspection, cancellation and recovery through the UI with project isolation and unsafe simulated-action refusal; update setup/operation/status evidence |

User decision 2026-10-29 on M1 recovery scope: the Runtime must recover after an owner crash at any point; Tasks interrupted by the crash are shown as unresolved and never re-executed. Resuming prior-generation work is outside M1. This amends the accepted e4c4 rule that unresolved originals block START (slice R in the [M1 remaining design](M1_REMAINING_DESIGN.md)).

The [standalone UI review prototype](ui-review/README.md) proposes light/dark tokens, navigation, project/context forms and six task states. Browser interaction and contrast checks passed; the user accepted the visual direction and navigation as the M1 basis on 2026-10-29. This is a fixture design artifact, not M1-06 implementation.

Runtime work can continue while visual review is pending. The user's visual review is still required; no screenshot or style proposal counts as approved by elapsed time. Each implementation remains a separate cohesive reviewed change. All default execution stays offline and fixture-only.

- Historical handoff 2026-10-28: development was quota-paused. Claude Code status-line quota at `2026-10-28T11:01:58Z` reported 94 percent five-hour (reset at epoch `1793194800`, 2026-10-28T13:40:00Z) and 81 percent weekly used. No new task, review or agent may start until a fresh reading is below 90 percent. In flight: the e4c3c installed owner dispatch implementation worker in `../agent-harness-worktrees/fixture-owner-dispatch-impl`, branch `feat/fixture-owner-dispatch`, baseline `58f9ba2`, brief per the accepted [protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md); it may finish with a local commit and a report, but it is not reviewed or accepted. Next after the reset: inspect that branch (commit, report, `git diff --stat 58f9ba2`), then run independent Opus process/lifetime/authority acceptance of e4c3c; then define the e4c4 retained-history restart/abandoned-generation protocol before e4d.
- Historical handoff 2026-10-28: the [e4c3b owned visit implementation](FIXTURE_OWNED_VISIT.md) passed independent lifetime/authority/concurrency acceptance in `../agent-harness-worktrees/fixture-owned-visit-impl` (source `132ed92`, doc-only fix after review): 106 focused and 1614 full-suite tests, locked tools/build and a source-external installed-wheel smoke with 47 exact runtime pins. Next is the e4c3c installed owner dispatch implementation. Claude Code status-line quota at `2026-10-28T09:58:38Z` reported 71 percent five-hour and 77 percent weekly used.
- Historical handoff 2026-10-28: the [e4c3c installed owner dispatch protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md) passed independent decision review (first draft rejected for an unamended single-generation rule, unclassified discovery storage errors and undefined retry accounting; revision approved) in `../agent-harness-worktrees/fixture-installed-dispatch-protocol`, branch `docs/fixture-installed-dispatch`, baseline `4a9bb6b`. A new e4c4 gate (retained-history restart and abandoned-generation recovery) is sequenced before e4d. The e4c3b visit implementation is in progress in `../agent-harness-worktrees/fixture-owned-visit-impl`, branch `feat/fixture-owned-visit`, after two lead amendments to its protocol (START fact from control history; optional owner `control_lock`). Claude Code status-line quota at `2026-10-28T09:43:59Z` reported 61 percent five-hour and 76 percent weekly used.
- Historical handoff 2026-10-28: the [e4c3a existing Task resource implementation](FIXTURE_TASK_RESOURCES.md) passed independent filesystem/lifetime/composition acceptance in `../agent-harness-worktrees/fixture-task-resources-impl`, branch `feat/fixture-task-resources`, source `7732bec` plus test-only `ee09b3d`. 137 focused tests, 1507 full-suite tests (475.13 s, before the test-only addition), locked sync, Ruff lint/format, standard and clean mypy (112 files), wheel/sdist and a source-external installed-wheel preparation/closure/factory/audit smoke at revisions 1/2 with 47 exact runtime pins passed; 203 exports/85 public schema exposures and all prior source files are unchanged. Next is the e4c3b owned visit implementation.
- Historical handoff 2026-10-28: the [e4c3b owned visit protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md) passed independent decision review (first draft rejected for detachable offloaded checks, a registration lost-wakeup and deferred authorizer cancellation; revision approved) in `../agent-harness-worktrees/fixture-owned-visit-protocol`, branch `docs/fixture-owned-visit`, baseline `597b91a`. Source/tests/lock/toolchain are unchanged; no application test or visit implementation is claimed. e4c3a implementation is in progress in `../agent-harness-worktrees/fixture-task-resources-impl`, branch `feat/fixture-task-resources`; e4c3b implementation waits for its acceptance. Claude Code status-line quota at `2026-10-28T09:10:46Z` reported 21 percent five-hour and 69 percent weekly used.
- Historical handoff 2026-10-27: the e4c3 integration sequence and [e4c3a existing Task resource protocol](FIXTURE_TASK_RESOURCES_PROTOCOL.md) passed independent decision review in `../agent-harness-worktrees/fixture-dispatch-protocol`, branch `docs/fixture-dispatch-protocol`, baseline `66763d2`. Exact fixed Task backend/header/safety/lifetime/error rules and downstream admission/drain limits were checked; source/tests/lock/toolchain are unchanged and structural ASCII/local-link/diff checks passed. No new application run or dispatch implementation is claimed. Next is the standalone e4c3a existing-file composition implementation, followed by separately reviewed e4c3b owned visit and e4c3c installed owner/discovery/STOP protocols. e4d/e5, Task cancellation, UI, Roles and live providers remain gated. Supported read-only `account/rateLimits/read` at `2026-10-27T21:21:54Z` for `/home/sr/codex-work` reported 58 percent five-hour and 21 percent weekly remaining, actual 300/10080-minute windows, without a model turn.


- Historical handoff 2026-10-27: resumed and completed the unfinished e4c2 owner process in `../agent-harness-worktrees/fixture-owner-process-impl`, branch `feat/fixture-owner-process`, baseline develop `0005e0d`. The control-only implementation passed 39 focused and 1371 frozen full-suite tests (360.72 s), locked sync, Ruff lint/format, standard and clean mypy (110 files), wheel/sdist, source-external runtime-only installed-wheel lifecycle/replay/restart/refusal with 47 exact locked pins, preservation of 203 package exports/85 public schema exposures/118 prior direct schemas and all 51 prior source files, structural checks and independent process/lifetime/authority acceptance. Source/tests/toolchain stayed frozen through final checks. A deadline regression confirms an exact retained eligible BEGIN_STOP proof can be acknowledged late; independent early-STOP-before-READY and malformed escaped-command pre-IO probes passed. Next is the separate e4c3 dispatch/live-check/drain protocol; e4d/e5, Task cancellation, UI, Roles and live providers remain gated. Initial supported read-only `account/rateLimits/read` at `2026-10-27T20:51:39Z` for `/home/sr/codex-work` reported 98 percent five-hour and 27 percent weekly remaining; a subsequent `2026-10-27T20:56:55Z` observation reported 85 percent five-hour and 25 percent weekly, actual 300/10080-minute windows, without a model turn.


- Historical handoff 2026-10-26: e4c1 [fixed existing-resource factory](FIXTURE_RUNTIME_RESOURCES.md), source `3ab92b0`, passed independent filesystem/composition acceptance in `../agent-harness-worktrees/fixture-runtime-resources-impl`. Forty focused and 1332 frozen full-suite tests (431.75 s), locked sync/Ruff/standard and clean mypy (108 files), wheel/sdist, external installed-wheel fixed-root preparation/binding/BUSY-report audit at source revisions 1/2, all 47 exact runtime pins, preservation of 203 package exports/85 public schema exposures/118 direct schemas and all 50 prior source files, plus structural checks passed. No owner or dispatch authority is added. Initial resumed read-only quota at `2026-10-26T09:11:44Z` for `/home/sr/codex-home` was 98 percent five-hour and 100 percent weekly; latest supported `account/rateLimits/read` at `2026-10-26T09:28:49Z` was 74 percent five-hour and 96 percent weekly, actual 300/10080-minute windows, without a model turn. The separate [e4c2 fixture ownership/process protocol](FIXTURE_OWNER_PROCESS_PROTOCOL.md) is now independently accepted without implementation; its control-only process implementation is next, followed by e4c3 dispatch/live checks/drain; e4d/e5, Task cancellation, UI, Roles and live providers remain gated.

- Historical handoff 2026-10-26: development is quota-paused after supported read-only Codex CLI `account/rateLimits/read` at `2026-10-26T09:07:57Z` for `/home/sr/codex-work` reported 10 percent five-hour and 86 percent weekly remaining, actual 300/10080-minute windows, without a model turn. The active protocol/acceptance work is complete. Accepted and integrated: e4b3c audit `2231ff6` (47 focused, 1282 full), combined e4b3 integration `d1365ab`, F05 cancellation drain `14064d7` (10 new cases, 134 focused and 1292 frozen full tests in 385.22 s, required locked tools/build, external 47-pin smoke, preservation and independent lifetime review), and e4c1 resource protocol `ce9d3cf` (source/structural/decision review only). Latest pre-handoff develop is `f6ecb93`. Next is implementation of [the accepted e4c1 protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md), not owner/dispatch. A clean `feat/fixture-runtime-resources` worktree at `../agent-harness-worktrees/fixture-runtime-resources-impl` was prepared from `f6ecb93` before the pause; it has no authored changes or agent assignment. The temporary self-contained brief is `/tmp/agent-harness-runtime-resources-impl.jMHZV4/brief-implementation.md`; the checked-in protocol remains the durable authority. After fresh quota above 10 percent, inspect/fast-forward that clean topic to current develop before work and assign one worker/new source/tests/reference plus independent review. No new development task or agent assignment began after the threshold reading. e4c2/c3, e4d/e5, M1-05f, UI, Roles and live providers remain open.

- Historical handoff 2026-10-26: resumed from clean develop `4b12b88` after supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-26T07:49:48Z` for `/home/sr/codex-work` reported 97 percent five-hour and 99 percent weekly remaining, actual 300/10080-minute windows, without a model turn. The previous quota pause is historical. The e4b3c read-only observation audit in `../agent-harness-worktrees/fixture-observation-audit-impl` passed independent risk acceptance: 47 focused and 1282 frozen full-suite tests (364.63 s), locked tools/both mypy modes (105 files), wheel/sdist, source-external real bound/report/closure/BUSY/refusal smoke at selected revisions 1/2 with 47 exact runtime pins, preserved 203 package exports/85 schema exposures, 117 direct schemas and all 49 existing source files, plus structural checks. The smoke uses development test helpers. The combined e4b3 journal-integration gate subsequently passed independent acceptance in `../agent-harness-worktrees/fixture-journal-integration-acceptance`, reusing this unchanged-source evidence and passing source/test/lock equality plus structural checks. F05 whole-run cancellation draining subsequently passed independent lifetime-risk acceptance: 10 new cases, 134 focused and 1292 frozen full-suite tests (385.22 s), locked tools/both mypy modes (106 files), wheel/sdist, external cancellation/lock/re-entry smoke with 47 exact runtime pins and preservation/structural checks. The e4c1 fixed existing-resource binding protocol subsequently passed independent decision review in `../agent-harness-worktrees/fixture-owner-dispatch-protocol`; its implementation is next. e4c2 ownership/process and e4c3 dispatch/live-check/drain require separate protocols; e4d/e5 and M1-05f remain gated.

- Historical handoff 2026-10-25: e4b3b actual intent binding passed independent acceptance in `../agent-harness-worktrees/fixture-intent-binding-impl`, source checkpoint `5b6b062`, with separately reviewed readiness helper repair `0435b32`. 147 combined focused and 1235 frozen combined full-suite tests (425.43 s), locked sync, Ruff lint/format, both mypy modes (103 files), wheel/sdist, source-external real binding/replay/refusal/lease smoke at selected revisions 1/2 with 47 exact runtime pins, unchanged prior package exports/schemas and direct-module schemas, structural checks and independent risk acceptance passed. The e4b3c [observation audit protocol](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md) passed independent decision review; its implementation is unstarted. Development is quota-paused after supported read-only `account/rateLimits/read` at `2026-10-25T21:03:48Z` for `/home/sr/codex-home` reported 7 percent five-hour and 55 percent weekly remaining, actual 300/10080-minute windows, without a model turn. The active acceptance finished; no audit implementation or new assignment started after this reading. Resume only after fresh supported five-hour quota above 10 percent or explicit policy change.

- Historical handoff 2026-10-25: the e4b3a historical control-fact read passed independent acceptance in `../agent-harness-worktrees/runtime-control-history` from develop `14fa1aa`. 84 combined focused and 1212 frozen full-suite tests (380.81 s), locked sync, Ruff lint/format, both mypy modes (101 files), wheel/sdist, source-external two-mode history/lifecycle/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas plus prior direct-module schemas, structural checks and independent persistence-risk acceptance passed. Selected history is data, without active-owner or dispatch authority. The e4b3b validated intent-binding protocol passed independent decision review in `../agent-harness-worktrees/fixture-intent-binding`; its implementation awaits local protocol integration. Fresh supported read-only quota at `2026-10-25T20:37:05Z` for `/home/sr/codex-home` reported 63 percent five-hour and 64 percent weekly remaining, actual 300/10080-minute windows, without a model turn.

- Historical handoff 2026-10-25: resumed at develop `99ec36c` after integrating the independently accepted F04 correction and its final documentation. Fresh supported read-only `account/rateLimits/read` at `2026-10-25T20:18:17Z` for `/home/sr/codex-home` reported 98 percent five-hour and 69 percent weekly remaining (actual 300/10080-minute windows), without a model turn. The [e4b3a historical control-fact protocol](RUNTIME_CONTROL_HISTORY_PROTOCOL.md) passed independent decision review; implementation is next. Current/exact entity APIs do not expose facts at a global cutoff. No history implementation, actual-fact verifier or fixture dispatch exists.

- Historical handoff 2026-10-25: e4b2a intent retention, e4b2b observation retention and F04 literal-sensitive owned DDL validation are independently accepted. Observation source `07f266f` is integrated into develop `513d0e1`; F04 source `aaf3906` passed combined checkpoint `f84ff50` with 113 focused and 1193 full tests (357.37 s), locked tools/both mypy modes (99 files), wheel/sdist, both isolated 47-pin lifecycle smokes and preservation of 196 exports/83 public plus 6 direct schemas. Development is quota-paused: supported read-only observation at `2026-10-25T20:08:07Z` for `/home/sr/codex-work` reported 8 percent five-hour and 54 percent weekly, actual 300/10080-minute windows, without a model turn. Active checks and acceptance are complete; no new batch or assignment began after this reading. Resume only above 10 percent on a fresh supported reading or explicit policy change, then review e4b3 actual-fact integration before owner/dispatch.

- Historical handoff 2026-10-25: e4b2a retention is independently accepted and integrated in develop `02a2a70` (source `e2fd48b`). The e4b2b [observation protocol](DISPATCH_OBSERVATION_PROTOCOL.md) passed independent decision review in `../agent-harness-worktrees/dispatch-observations`. Fresh supported read-only quota at `2026-10-25T19:37:55Z` for `/home/sr/codex-work` reported 63 percent five-hour and 63 percent weekly remaining, without a model turn. No observation implementation, integration or fixture dispatch is enabled.

- Historical handoff 2026-10-25: e4b2a standalone immutable intent retention passed independent acceptance in `../agent-harness-worktrees/dispatch-intent-storage-impl` from develop `fa17969`. 66 final focused tests and 1146 full-suite tests (467.21 s) on unchanged production source, locked sync, Ruff lint/format, both mypy modes (94 files), wheel/sdist, source-external isolated lifecycle/pagination/refusal/reopen smoke with all 47 exact runtime pins, preserved 196 public exports/83 schemas and original intent schema, structural checks and independent persistence-risk acceptance passed. The final deterministic checksum-test correction is test-only and passed the final focused/tool checks after the full suite. Initial supported read-only `account/rateLimits/read` at `2026-10-25T19:10:31Z` for `/home/sr/codex-work` reported 98 percent five-hour and 68 percent weekly remaining, without a model turn. Next is the separately reviewed observation/recovery contract before journal implementation and e4b3 integration. No observation, dispatch, Task or live-provider behavior is approved by this slice.

- Historical handoff 2026-10-25: e3b preparation, e4a immutable mode and e4b1 pure intent passed independent acceptance and are integrated into develop at `9e20b43`. Final-source verification: 1109 tests (332.16 s), locked tools, both mypy modes, wheel/sdist, 47-pin preparation/intent wheel smoke, prior 196 exports/83 schemas and structural checks. The e4b2a immutable intent retention protocol passed independent decision review in `../agent-harness-worktrees/dispatch-intent-storage`. Development is quota-paused: supported read-only observation at `2026-10-25T15:57:43Z` for `/home/sr/codex-home` reported 9 percent five-hour and 70 percent weekly remaining without a model turn. The active protocol/review is complete; no backend or new assignment started after that reading. Resume only after a fresh supported reading above 10 percent or explicit policy change, then implement this accepted retention backend before separately gated observations/integration. Remaining observations, integration, owner/dispatch, cancellation, UI, Roles and live-provider work stay gated.

- Historical handoff 2026-10-25: e3b preparation and e4a immutable mode are independently accepted and integrated into develop. The e4b1 pure intent protocol is independently accepted at `38a4f95`; its pure implementation is independently accepted in `../agent-harness-worktrees/fixture-dispatch-intent`. It passed 1109 final-source full-suite tests (332.16 s), 6 focused tests, required tools/build, 47-pin genuine preparation/intent wheel smoke, preserved schemas/exports and structural checks; the reviewed topic is integrated locally at `9e20b43`. Next is the separate e4b2 durable intent/observation protocol, followed by e4b3 store integration and e4c/d fixture Runtime work. No journal, fixture owner or Task dispatcher is enabled.

- Historical handoff 2026-10-25: e3b configuration-only preparation is independently accepted and integrated at `7d0b811`; the e4a immutable mode protocol is independently accepted at `f87afe6`. Its standalone backend extension is independently accepted in `../agent-harness-worktrees/fixture-runtime-mode-impl`. It passed 1103 final-source full-suite tests (335.54 s), 52 new and 159 combined focused tests, required tools/build, 47-pin two-mode wheel smoke, unchanged schemas/exports and structural checks; the reviewed topic is integrated locally at `9d688ce`. Next is implementation of the accepted e4b1 pure intent contract; e4b2/3 journal/storage integration still needs its own concrete protocol, followed by e4c separate fixture-owner process/draining and e4d whole-path acceptance. No fixture owner, Task dispatcher, product UI or live provider is enabled. Older handoffs are historical.

- Historical handoff 2026-10-25: resumed the unfinished M1-05e3b preparation module/tests at develop `b340641` in `../agent-harness-worktrees/fixture-task-preparation-impl`. The configuration-only context passed independent acceptance: 1035 full-suite tests (338.92 s) on unchanged production source plus 59 final focused tests after test-only boundary additions, required locked tools/build, source-external 47-pin history/lease smoke, prior 196 exports/83 schemas and structural checks. Initial current-profile read-only quota at `2026-10-25T14:57:49Z` for `/home/sr/codex-home` reported 98 percent five-hour and 84 percent weekly remaining, without a model turn. The reviewed topic is integrated locally into develop; next is the separate e4 fixture Runtime mode/process/dispatch protocol. e4/e5, cancellation, UI, live providers and product Roles remain gated. Older handoffs below are historical.

- Historical handoff 2026-10-25: M1-05e2 catalog (source `02b318b`) and M1-05e3a validated registration facade (source `9f099b6`) passed independent acceptance for local integration into develop. The facade passed 37 focused and 992 final-source full-suite tests, required locked tools/build, isolated wheel flows at selected revisions 1/2 with 47 exact runtime pins, and preservation of all 196 prior exports/83 schemas. It validates new fixture requests and source records, retains originals and provides opaque inspection; no Task preparation, dispatch-capable owner or operator submission exists. Next: separately review the e3b bounded configuration-history/owned Task-root preparation protocol. e4/e5, cancellation, product UI, live provider feasibility and individual product Roles remain open.
- Historical handoff 2026-10-25: resumed the existing M1-05e2 implementation at checkpoint `d303ac5` in `../agent-harness-worktrees/fixture-submission-store`, preserving and completing the two unfinished race-test files. Supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T13:18:30Z` for `/home/sr/codex-work` reported 98 percent five-hour and 84 percent weekly remaining, without a thread or model turn. The prior quota pause is lifted. The standalone backend and global index-integrity refinement passed independent persistence/recovery acceptance: 54 focused and 955 final-source full-suite tests, required locked tools/build, isolated 47-package wheel lifecycle smoke and prior-schema/export preservation. The e3a validated registration facade protocol subsequently passed independent decision review; implementation is next, with e3b Task preparation and e4/e5 separately gated. No submission facade or dispatcher is enabled.
- Historical handoff 2026-10-25: resumed clean develop `f00bed9` after supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T09:17:34Z` reported 98 percent five-hour and 100 percent weekly remaining for `/home/sr/codex-home`, without a model turn. The previous quota pause is historical. M1-05d2 local operator commands passed independent acceptance: 24 focused and 915 full-suite tests, required tool/build and source-external exact-lock wheel CLI/process checks passed. The separate test-only c2 contention release stabilization passed independent review and all 38 c2 tests. The M1-05e sequence and e1 pure request implementation passed independent acceptance; the e2 catalog protocol is independently accepted and standalone backend implementation is next, without Task creation/dispatch; no Task Runtime, HTTP/UI, provider or Role is enabled.
- Historical handoff 2026-10-25: development is quota-paused after supported read-only Codex CLI `account/rateLimits/read` at `2026-10-25T09:14:42Z` reported 0 percent five-hour and 84 percent weekly remaining, with no model turn. The already assigned M1-05d1 batch finished independent acceptance; source `33ed1e4`, 18 focused and 891 final-source full-suite tests, required tool/build/installed-wheel checks passed. M1-05c2 and combined local EMPTY_OWNER_ONLY ownership are also accepted. Next: separately review the M1-05d2 local operator protocol, only after a fresh supported reading above 10 percent or explicit policy change. No operator commands, HTTP writes, Task Runtime or product Role is enabled. Historical next-step/pause entries below are superseded.
- Historical session 2026-10-25: resumed from clean develop `571d2b0` after supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T08:07:02Z` reported 97 percent five-hour and 100 percent weekly remaining, with no model turn. Resume the existing `docs/empty-owner-process-protocol` worktree from checkpoint `fbed710`. The concrete revised M1-05c2 protocol, standalone empty-owner process (source `1fd1cba`) and combined local EMPTY_OWNER_ONLY ownership/process gate passed independent acceptance. M1-05d1 is subsequently independently accepted; next is the separately reviewed d2 operator protocol after lifting the current quota pause; no Task execution or new product UI is enabled. Historical pause and next-step entries below are superseded by this checkpoint.
- Quota pause `2026-10-25T05:10:54Z`: supported read-only Codex CLI 0.164.0 account/rateLimits/read reported 10 percent five-hour and 55 percent weekly remaining, without a model turn. Active implementation is complete and integrated: M1-05b journal (`40665d0`) and M1-05c1 primitives (`2a910b0`), with 835 final full-suite tests and required checks. The current topic checkpoints only the unaccepted M1-05c2 protocol draft; no review assignment or backend work started after the threshold. Resume only after a fresh supported reading above 10 percent or explicit policy change, then independently review this existing draft before implementation.
- Latest accepted foundation: M1-05c1 local owner primitives (`2a910b0`), independently reviewed with 835 full-suite tests, both mypy modes and actual exec/lock/process evidence. Next: review the concrete M1-05c2 empty-owner launch/control/recovery protocol before implementation. Fresh read-only quota at `2026-10-25T05:08:44Z` reported 14 percent five-hour and 56 percent weekly remaining.
- Latest accepted slice: M1-05b standalone EMPTY_OWNER_ONLY control journal (`40665d0`), independently reviewed and challenged; 806 full-suite tests and required checks passed. Next: M1-05c stable local owner lock and empty process, without Task/provider execution. Supported read-only quota at `2026-10-25T04:48:52Z` reported 43 percent five-hour and 60 percent weekly remaining, without a model turn.
- Session resume 2026-10-25: the supported read-only quota observation at `2026-10-25T04:09:17Z` reported 98 percent five-hour and 69 percent weekly remaining, without a model turn. The previous 9 percent pause is lifted. The checkpointed M1-05b journal protocol passed independent re-review; the standalone backend is now independently accepted and M1-05c empty-owner process coordination is next.
- Latest checkpoint 2026-10-25: development is quota-paused after supported read-only Codex CLI `account/rateLimits/read` at `2026-10-25T04:06:04Z` reported 9 percent five-hour and 55 percent weekly remaining; no model turn. M1-05b draft is on `docs/runtime-control-journal-design` in `../agent-harness-worktrees/runtime-control-journal-design`. Initial independent review rejected undefined active START/STOP cleanup; explicit terminal cleanup, abandoned-recovery sealing and recovery_only fencing are now drafted but not re-reviewed. A separate write-ID/no-op clarification reserves distinct registration write IDs with their own immutable receipt. Resume only after a fresh reading above 10 percent or an explicit policy change, then re-review this draft before backend implementation. Do not merge the pending design or describe M1-05b as accepted/implemented.
- Session 2026-10-25 (Codex lead): resumed from clean `develop` at `53098a6`. Supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T03:12:14Z` reported 87 percent five-hour and 68 percent weekly remaining; no thread or model turn was started. The earlier pause is lifted. Independent M1-04 milestone acceptance passed on `docs/m1-04-acceptance`; all 735 tests and required checks passed. F03 fixture-graph follow-ups also passed independent review, with 749 tests and required checks. The M1-05 implementation sequence and M1-05a pure lifecycle contracts passed independent review; 754 tests and required checks passed. The M1-05b control-journal protocol subsequently passed independent re-review; backend implementation is next. A supported read-only observation at `2026-10-25T03:55:20Z` reported 21 percent five-hour and 57 percent weekly remaining, without a model turn; that observation is historical and the newer quota pause above takes precedence. Current critic routing follows the developer delegation policy.
- Session 2026-10-23/24 (Claude Code lead): five-hour usage readings from the Claude Code status line stayed at or below 52 percent used, including after a window reset; M1-04h through M1-04l were designed, reviewed, implemented and accepted. The last acceptance ended at 79 percent five-hour used (`2026-10-23T23:27Z`); per the lead pacing rule no new slice was started, and the owner asked to shut the machine down after M1-04l.
- Earlier resume: Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-23T19:27:33Z` reported 99 percent five-hour and 100 percent weekly remaining. No thread or model turn was started. The previous pause is lifted; M1-04d standalone artifact-byte persistence is now complete.
- Previous pause: after finishing M1-04c, the same supported read-only method at `2026-10-23T19:20:05Z` reported 9 percent five-hour and 86 percent weekly remaining. The active slice was complete and new batches were paused until the current resume observation.
- Earlier pause source: the user reported 5 percent remaining in the five-hour window on 2026-10-23. This is a development-session policy, not a product Runtime quota setting.
- Earlier resume evidence: Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-23T14:17:50Z` returned 98 percent remaining for the 300-minute window and 84 percent for the 10080-minute window. No thread or model turn was started. These readings and pauses are historical; the latest session observation above governs resumed development.
- Historical accepted-work snapshot through M1-05a: M0-01 toolchain, M0-02 configuration/execution data contracts, M0-03 provider exchange contracts (`ea4fcab`), M0-05 recovery research (`e4c142f`), M0-06 local lifecycle design (`9cc5335`), M1-01a/M1-02 configuration storage (`1af7b4f`), M1-01b execution interfaces (`3aaf7d3`), M1-03 offline fake provider (`62b19ed`), M1-04a per-Run execution persistence (`e76f4db`), M1-04b provider invocation journal (`935a24f`), F01 SQLite capacity classification (`872fc3a`), M1-04c offline graph bridge (`a008070`), M1-04d artifact content (`ed2978c`), F02 distinct artifact identity (`a616e32`), M1-04e fixture evaluation (`207952e`), M1-04f bounded Task journal (`281098b`), M1-04g scoped history (`78cd6b0`), M1-04h artifact/report publication (`ba1f466`), M1-04i terminal Run projection (`a07a547`, `bbbe916`), M1-04j journal closure evidence (`ea86c26`, `1210133`, `ee4a0df`), M1-04k closure coordinator (`af78ae5`), M1-04l fixture Task graph (`d880e19`), independent M1-04 milestone acceptance (`8db5c44`), F03 fixture-graph follow-ups (`ede1416`), M1-05 implementation design (`1a6d45d`), M1-05a pure lifecycle contracts (`8e98b74`), and the separately requested local launcher/bootstrap. Historical validation: 754 tests, lint/format, strict typing, lock/build/isolated wheel checks. M0-02 also passed 50 targeted adversarial probes; that count applies only to M0-02.
- Developer tooling: the user authorized task-needed MCP and project skills setup, including repository `.codex` configuration. No additional developer MCP or skill installation was needed through M1-04c. Developer tooling remains separate from Harness-owned product Runtime configuration.
- Local start: `./launcher.sh`, with API docs at `http://127.0.0.1:8000/docs`; it does not start product Runtime or execute tasks. Ctrl-C stops the server.
- Next work: implement the accepted [e4c3c installed owner dispatch protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md) over the independently accepted [e4c2 owner](FIXTURE_OWNER_PROCESS.md), then define the e4c4 retained-history restart/abandoned-generation protocol before e4d. The e4c1 existing-resource factory, observation audit, combined e4b3 integration and F05 cancellation drain are accepted. Fixture dispatch/drain and whole-path acceptance remain gated e4c3/d; e5 transport, cancellation, UI, live providers and individual user-collaborative product Roles remain open.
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
- Status: complete after independent decision review; design commit `1a6d45d`. The M1-05a-f delivery sequence and first pure contract design passed; the reviewer clarified that journal deadline enforcement concerns the eligible operation transition, not the later observation timestamp. The design incorporates that clarification. ASCII, local-link and diff checks passed; no application test was run for this documentation-only change. Supported read-only quota at `2026-10-25T03:44:04Z` reported 39 percent five-hour and 60 percent weekly remaining; no model turn.

## 35. M1-05a Runtime lifecycle data contracts

- Objective: implement the reviewed pure owner/process identity, owner record, START/STOP command and acknowledgment models as immutable versioned data, without Runtime behavior.
- Baseline/worktree: `develop` at `04cf4ca`, including design commit `1a6d45d`; branch `feat/runtime-lifecycle-contracts`, worktree `../agent-harness-worktrees/runtime-lifecycle-contracts`.
- Ownership: worker owns new `contracts/runtime.py`, additive contracts exports, focused new tests and `docs/RUNTIME_CONTRACTS.md`. Lead owns Git, README, AGENTS and existing status/contract/design documents. An independent critic reviews the shared contract.
- Acceptance: implement all M1-05a fields and cross-field rules in [the accepted design](RUNTIME_CONTROL_DESIGN.md#m1-05a-data-contract), strict bounded native identity/generation/token inputs, UTC and terminal/acknowledgment chronology, exact operation/generation/state binding, valid historical times and immutable JSON/schema behavior. Preserve all existing models and schemas. No state discovery or execution.
- Verification: focused invalid/edge inputs and schema round trips; locked sync, Ruff lint/format, mypy, full pytest, distributions, exact-lock source-external installed-wheel smoke, ASCII/link/diff checks and independent review.
- Exclusions: persistence, transition authority, clock/filesystem/process/lock inspection, token generation, Runtime entry points, HTTP/UI, task queue/cancellation, providers, Roles or external actions.
- Status: complete after independent shared-contract review; source commit `8e98b74`. Five focused and 754 full-suite tests (276.91 s), locked sync, Ruff lint/format, mypy, wheel/sdist, ASCII/local-link/diff checks and source-external exact-lock installed-wheel validation passed. All 36 prior public model schemas remained identical and all 47 applicable locked runtime versions matched. Lead review corrected negative-case setup that had masked intended validators behind missing acknowledgment data; nested child immutability and rule-specific cases passed before the final suite. Preliminary cancelled runs are not counted as verification. No Runtime journal, process/lock behavior, new route or supported launch command is implemented. Supported read-only quota at `2026-10-25T03:55:20Z` reported 21 percent five-hour and 57 percent weekly remaining; no model turn.

## 36. M1-05b Runtime control journal protocol design

- Objective: specify the owned standalone SQLite Runtime control journal, semantic mutation/CAS/replay API, identity and deadline rules before backend implementation.
- Baseline/worktree: `develop` at `1fa0cdd`; branch `docs/runtime-control-journal-design`, worktree `../agent-harness-worktrees/runtime-control-journal-design`.
- Ownership: lead owns design, Git and status documentation; an independent critic reviews the persistence/recovery protocol. No application code is changed.
- Design: [Runtime Control Journal Protocol](RUNTIME_CONTROL_JOURNAL_DESIGN.md). Initial mode is EMPTY_OWNER_ONLY; no Task/provider/child execution is supported. OS observations and owner-lock enforcement remain M1-05c responsibilities.
- Acceptance: concrete format and bounded retained history, global CAS and exact original receipts, atomic command/owner decisions, stale-owner/deadline behavior, explicit abandoned recovery and real implementation failure-path criteria; no authority claims from a row/token alone. Independent decision review and ASCII/link/diff checks required.
- Exclusions: backend implementation, actual ownership/launch/signals, Task integration, live providers, UI and release promotion.
- Status: complete after independent decision re-review. The terminal binding cleanup, recovery_only fence, sealed terminal abandoned recovery and distinct duplicate-registration receipt rules resolve both prior blocking findings. Independent review of the actual diff and ASCII/local-link checks passed; no application test is claimed for this documentation-only design. Backend implementation and M1-05c OS ownership remain open. Development resumed after supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T04:09:17Z` reported 98 percent five-hour and 69 percent weekly remaining; no thread or model turn was started.

## 37. M1-05b standalone Runtime control journal

- Objective: implement the accepted owned SQLite control journal with atomic semantic command/owner transitions, global CAS, immutable original receipts and bounded defensive reads in EMPTY_OWNER_ONLY mode.
- Baseline/worktree: `develop` at `4cf3169`; branch `feat/runtime-control-journal`, worktree `../agent-harness-worktrees/runtime-control-journal`.
- Ownership: worker owns new state contracts/backend, additive exports, focused tests/helpers, actual-header registry extension and the storage implementation document. Lead owns Git and status/design documentation; an independent critic reviews persistence and recovery.
- Design: [Runtime Control Journal Protocol](RUNTIME_CONTROL_JOURNAL_DESIGN.md), independently accepted after re-review. Kernel ownership and process observations remain M1-05c responsibilities.
- Acceptance: exact original replay and distinct duplicate-registration receipts; global CAS and immutable identities; deadline/clock rules; active-binding cleanup, late same-owner STOP confirmation and abandoned recovery sealing; bounded chains/pages/payloads; corruption/foreign-format refusal; genuine initialization/claim races and before/after actual commit crashes.
- Verification: focused failure/concurrency/crash tests, locked sync, Ruff lint/format, mypy, full pytest, distributions, source-external exact-lock wheel save/reopen/replay smoke, existing schema preservation, ASCII/local-link/diff checks and independent review.
- Exclusions: OS owner locks/process launch/signals, Task queue/dispatch/cancellation, HTTP/UI, live providers, product Roles and release promotion.
- Status: complete after independent persistence-risk acceptance; source commit `40665d0`. Sixty-two focused and 806 full-suite tests (288.81 s), locked sync, Ruff lint/format, mypy, wheel/sdist, ASCII/local-link/diff checks and source-external exact-lock installed-wheel lifecycle/reopen/replay smoke passed. All 42 prior public model schemas and 47 applicable locked runtime dependency versions matched. Review found semantic history/receipt binding, constructor contention, page-bound and abandoned-acknowledgment defects; focused regressions resolved them. A scalar cursor could not support a limit-one two-command transaction, so an independently approved composite cursor replaced it without changing the durable schema. A targeted challenger then exposed receipt/replay paths bypassing full chain validation; the common bounded check fixed both, and the original payload/deleted-predecessor probes passed. Earlier cancelled full-suite runs are not counted. No owner process, OS lock or Task integration is implemented.

## 38. M1-05c owner primitives and empty-process sequence

- Objective: refine M1-05c into independently verifiable c1 stable owner-lock/process-observation primitives, then a separately reviewed c2 empty-owner coordinator and process.
- Baseline/worktree: `develop` at `393cc7e`; branch `docs/runtime-owner-process-design`, worktree `../agent-harness-worktrees/runtime-owner-process-design`.
- Ownership: lead owns design/Git/status documentation; an independent critic reviews lock inheritance, identity observations and delivery boundaries.
- Design: [Local Owner Process Sequence](RUNTIME_OWNER_PROCESS_DESIGN.md). c1 does not mutate the journal or launch a product owner. c2 requires its own concrete protocol review before implementation.
- Acceptance: explicit owned local paths, stable non-inherited kernel lock, bounded strict Linux identity observations, honest uncertainty, real concurrency/exit/exec evidence and no unsupported containment or takeover claim.
- Status: complete after independent decision review. The initial review found that arbitrary lock basenames could create two same-root owners; the accepted c1 API now derives exactly runtime-owner.lock from the explicit canonical state root. ASCII/local-link/diff checks passed; no application test is attributed to this documentation-only design. c1 implementation is next; c2 remains gated on its own protocol.

## 39. M1-05c1 local owner lock and process observations

- Objective: implement the accepted stable fixed-name owner-lock lease and bounded read-only Linux process observations, with genuine contention, abrupt-exit and exec-inheritance evidence.
- Baseline/worktree: `develop` at `d887e6d`; branch `feat/local-owner-primitives`, worktree `../agent-harness-worktrees/local-owner-primitives`.
- Ownership: worker owns the new runtime package/primitives, focused tests/helper and implementation document. Lead owns Git and status/design docs; an independent critic reviews concurrency and identity behavior.
- Design: [Local Owner Process Sequence](RUNTIME_OWNER_PROCESS_DESIGN.md), c1 only. The lock API derives runtime-owner.lock from the canonical explicitly owned root. Observations preserve unknown/missing/mismatched identity separately and never authorize signaling or takeover.
- Acceptance: stable inode/path validation, nonblocking ownership and actual non-inheritance across exec; bounded strict process observations and uncertainty; no import side effects or existing schema/journal behavior change.
- Verification: focused real-process and negative observations, locked sync, Ruff lint/format, mypy, full pytest, wheel/sdist, source-external exact-lock primitive smoke and prior public-schema compatibility, ASCII/local-link/diff checks and independent review.
- Exclusions: journal mutation, owner process/launch/commands, Task/provider execution, signals or containment, HTTP/UI and release promotion.
- Status: complete after independent concurrency/identity acceptance; source `2a910b0`. Twenty-nine focused and 835 full-suite tests (292.91 s), locked sync, Ruff lint/format, standard and clean mypy, wheel/sdist, ASCII/local-link/diff and source-external exact-lock primitive smoke passed. The wheel checked actual identity/mismatch, contention, inode/byte preservation and exec descriptor release while the benign child remained alive. All 42 existing public schemas and 47 applicable locked runtime versions matched. Review found unsanitized descriptor syscall errors; cause-preserving typed wrappers and root/lock fstat/inherit regressions fixed them. Combined unreadable boot/missing PID returns UNKNOWN. A narrowly scoped TypeAdapter cast fixes baseline cache-dependent typing diagnostics without changing any schema or behavior. No owner process, journal mutation or Task/provider execution is implemented.

## 40. M1-05c2 empty-owner process protocol checkpoint

- Objective: make the next empty-owner launch/control/recovery boundary concrete before process implementation.
- Baseline/worktree: develop after accepted c1; branch `docs/empty-owner-process-protocol`, worktree `../agent-harness-worktrees/empty-owner-process-protocol`.
- Ownership: lead owns the protocol, Git and status docs. An independent critic reviews the concrete control/recovery decision; no implementation is assigned yet.
- Draft: [Empty Owner Process Protocol](EMPTY_OWNER_PROCESS_PROTOCOL.md). Fixed state-root mapping, durable intent before bounded candidate launch, lock before claim/READY, composite discovery, STOP ordering and conservative empty-only recovery are proposed.
- Status: complete after independent decision re-review on 2026-10-25, resuming the saved checkpoint `fbed710`. The accepted protocol specifies result/inspection semantics, fixed isolated launch, exact ambiguous-write replay, cooperative wait/storage/error budgets, same-command contention, pre-READY STOP discovery and conservative abandoned recovery. Initial review found expired registration had no local budget; a separate 1-second registration budget resolved that contradiction without authorizing execution. ASCII/local-link/diff checks passed; no application tests or process behavior are claimed. Implementation is next.

## 41. M1-05c2 empty-owner process implementation

- Objective: implement the accepted [empty-owner protocol](EMPTY_OWNER_PROCESS_PROTOCOL.md) as a standalone local control-only coordinator and installed process entry, with no Task/provider execution.
- Baseline/worktree: develop `35cf74e`; branch `feat/empty-owner-process`, worktree `../agent-harness-worktrees/empty-owner-process`.
- Ownership: worker owns runtime coordinator/entry modules, necessary compatibility-preserving lazy state exports, focused process tests/helper and `docs/EMPTY_OWNER_PROCESS.md`. Lead owns Git, README, plan and accepted-design status. An independent critic reviews concurrency, recovery and launch boundaries after verification.
- Acceptance: real concurrent and repeated starts, durable intent/readiness/STOP ordering, exact generation/command fencing, finite deadline/storage/error behavior, safe signal flags, installed isolated launch and conservative empty-only abandoned reconciliation. Existing pure schemas, durable formats, c1 behavior and bootstrap commands stay compatible.
- Verification: focused real-process/crash/negative cases, locked sync, Ruff lint/format, standard and clean mypy, full pytest, wheel/sdist, source-external exact-lock process smoke and prior-schema comparison, ASCII/local-link/diff checks and independent risk review. A challenger requires a concrete remaining failure hypothesis.
- Exclusions: Task/Run stores or graph execution, providers/models, product Roles, UI/HTTP/operator commands, process-tree containment, external writes, release promotion and pushes.
- Status: complete after independent acceptance, source `1fd1cba`, including the combined local EMPTY_OWNER_ONLY c1/c2 gate. Thirty-eight final focused tests, Ruff lint/format, standard and clean mypy (73 files), distributions and source-external installed-wheel process smoke passed. The 872-test full run (307.96 s) predates a narrow constructor OSError wrapper; final error-only behavior passed its disappearing-root regression and all focused/tool/build/wheel checks. The later test-only discovery assertion fix waits for actual STOP SUCCEEDED and then samples fresh state; 38 focused tests and three individual race-case repeats passed. Independent review explicitly accepted bounded full-suite evidence reuse and does not claim a final source/test full run. It reproduced raw public-storage/path error gaps and validated their typed wrappers, checked fresh timeout observations and pre-spawn deadline guards, and matched all 66 prior public schema exports, 138 export names and 58 installed locked package versions. ASCII/local-link/diff checks passed. No provider, Task dispatch, containment, product Role, UI or new operator command is accepted. M1-05d is next.

- Subsequent test-only contention-release stabilization (`test/empty-owner-contention-release`, baseline `4119096`) passed independent review on 2026-10-25. During the operator suite, the unchanged c2 test observed SQLITE_BUSY when committing its no-write BEGIN IMMEDIATE reservation with timeout=0 while the child read the journal. Releasing that empty reservation with rollback preserves the 2-second contention interval and every recovery/receipt assertion. Independent two-connection probes reproduced busy commit and successful rollback. Five exact-test repeats, all 38 c2 tests, focused Ruff/format, ASCII and diff checks passed; no Runtime source, schema or requirement changed and no new full-suite result is claimed for this test-only delta.

## 42. M1-05d1 independent local configuration/control service design

- Objective: define the next explicit local service boundary while preserving independent configuration availability and accepted empty-owner control.
- Baseline/worktree: develop `892ddb9`; branch `docs/local-control-service-design`, worktree `../agent-harness-worktrees/local-control-service-design`.
- Ownership: lead owns the design/Git/status docs; an independent critic reviews root/path validation, lazy domain independence and API scope.
- Design: [Local Control Service](LOCAL_CONTROL_SERVICE_DESIGN.md). d1 is a synchronous facade only; d2 operator commands need their own concrete protocol and implementation. No HTTP/UI surface or Task dispatch is approved.
- Acceptance: exact existing configuration/runtime semantics, explicit fixed root/path wiring, model validation before database creation, independent unavailable/foreign stores, typed path failures and realistic local trust/budget limits.
- Status: complete after independent decision re-review. Initial review found that a safe root could contain a world-writable configuration file; explicit mode refusal and exclusive 0600 provisioning close the other-UID write path without changing backend formats. ASCII/local-link/diff checks passed; no application tests or service behavior are claimed. Implementation is next. The initial supported read-only observation for this new batch at `2026-10-25T08:55:50Z` reported 27 percent five-hour and 89 percent weekly remaining; no model turn. No implementation or application test is claimed.

## 43. M1-05d1 local configuration/control service implementation

- Objective: implement the independently accepted [service contract](LOCAL_CONTROL_SERVICE_DESIGN.md) as one explicit synchronous facade with independent lazy configuration and empty-owner control.
- Baseline/worktree: develop `d1f0f9c`; branch `feat/local-control-service`, worktree `../agent-harness-worktrees/local-control-service`.
- Ownership: worker owns new local_service.py, focused tests and implementation document. Lead owns Git/status/design docs; the independent critic reviews the same active batch before integration.
- Acceptance: strict validated inputs before provisioning, fixed exclusive 0600 configuration-file creation, safe root/file revalidation, exact existing immutable/CAS/snapshot/control behavior and independent foreign/busy stores. No changes to accepted backends/c2 or HTTP/launcher behavior.
- Verification: focused composition/negative cases, locked sync, Ruff/format, both mypy modes, full pytest, distributions, installed-wheel exact-lock service/process smoke, schema compatibility, ASCII/local-link/diff checks and independent review.
- Status: complete after independent acceptance, source `33ed1e4`. Eighteen focused and 891 final-source full-suite tests (296.81 s), locked sync, Ruff/format, standard and clean mypy (75 files), wheel/sdist and source-external exact-lock service/process smoke passed. Independent checks matched 68 prior public schema exports, 147 export names and 58 installed locked package versions. No source changed after final verification. ASCII/local-link/diff checks passed. The active batch was finished after new-work quota pausing; latest supported read-only observation at `2026-10-25T09:14:42Z` is 0 percent five-hour and 84 percent weekly remaining. No new batch/assignment may start until a fresh supported reading is above 10 percent or the user changes the policy. d2 operator commands, HTTP/UI, Task dispatch, Roles and providers remain open.

## 44. M1-05d2 local operator protocol

- Objective: define eight bounded local configuration/control commands over the accepted d1 facade, with explicit immutable inputs, sanitized public Runtime projections and exact retry behavior.
- Baseline/worktree: develop `f00bed9`; branch `docs/local-operator-protocol`, worktree `../agent-harness-worktrees/local-operator-protocol`.
- Ownership: lead owns protocol/Git/status docs; an independent critic reviews transport, retry, token omission and domain independence. No implementation assignment before decision acceptance.
- Design: [Local Operator Protocol](LOCAL_OPERATOR_PROTOCOL.md). Explicit existing root and Runtime ID, bounded UTF-8 JSON import, eight exact operations, allowlisted ASCII JSON responses and stable exit categories.
- Acceptance: preserve accepted service/c2 behavior and formats; validate before state IO; distinguish unresolved/refused/succeeded commands and non-atomic observations; omit owner tokens and free-form diagnostics; no retry or retargeting authority from output loss. Independent decision review plus ASCII/link/diff checks.
- Exclusions: application code, HTTP/UI/launcher changes, Tasks, Roles, providers, paid calls, release promotion and pushes.
- Status: complete after independent decision review. The reviewer checked parsing-before-state, bounded imports/outputs, exact retry and observation semantics, and public token/reason/diagnostic omission against the actual accepted service and Runtime models. ASCII/local-link/diff checks passed. No application test or command behavior is claimed. Command implementation is next.

## 45. M1-05d2 local operator implementation

- Objective: implement the independently accepted [operator protocol](LOCAL_OPERATOR_PROTOCOL.md) through the unchanged local service, as eight bounded explicit local commands.
- Baseline/worktree: develop `4119096`; branch `feat/local-operator`, worktree `../agent-harness-worktrees/local-operator`.
- Ownership: worker owns new operator.py, focused tests and implementation reference. Lead owns Git/status/design documents; an independent critic reviews the completed transport/control boundary.
- Acceptance: strict bounded input before state IO, allowlisted ASCII JSON output and stable exit codes, token/diagnostic-free Runtime projections, real configuration and empty-owner process composition, exact retry after interruption and preserved domain independence.
- Verification: focused subprocess/negative tests, locked sync, Ruff lint/format, both mypy modes, full pytest, wheel/sdist, source-external exact-lock CLI/process smoke, unchanged public schemas/exports, ASCII/link/diff checks and independent review.
- Exclusions: backend/service changes, new durable formats or dependencies, HTTP/UI/launcher, Tasks, providers, Roles, paid calls, main promotion and pushes.
- Status: complete after independent acceptance. Twenty-four focused and 915 final-source full-suite tests (297.25 s), locked sync, Ruff/format, standard and clean mypy (77 files), wheel/sdist and source-external installed-wheel inspect/START/STOP passed. All 68 existing schemas and 147 exports are unchanged; the wheel runtime smoke matched 45 applicable pins and a separate compatibility check matched 47 installed locked dependencies. Real configuration saves work before/during/after the owner; output loss after save preserves exact replay. The first full run failed in the unchanged c2 zero-timeout test-release race; its isolated rerun and final full suite passed. The separately reviewed test-only stabilization is recorded in section 41 and its 38-test c2 evidence is reused at integration. No Task/Run/graph, backend/service, HTTP/launcher, provider or product Role changed. Initial read-only quota at `2026-10-25T09:21:41Z` for `/home/sr/codex-home` reported 92 percent five-hour and 99 percent weekly remaining, without a model turn.

## 46. M1-05e fixture submission sequence and first pure request contract

- Objective: define ordered submission/catalog/preparation/owner/operator gates and the first bounded pure request envelope without importing orchestration into contracts or granting Task execution.
- Baseline/worktree: develop `4ca6c24` after accepted d2 and test-only contention release stabilization; branch `docs/fixture-submission-sequence`, worktree `../agent-harness-worktrees/fixture-submission-sequence`.
- Ownership: lead owns sequence/Git/status docs; an independent critic reviews dependency direction, payload limitations, configuration revision history and actual owner fencing.
- Design: [Fixture Submission Sequence](FIXTURE_SUBMISSION_SEQUENCE.md). e1 is a frozen opaque bounded fixture request envelope; e2-e5 need separate storage, cross-store, process and transport protocols. A request envelope is not a validated Task spec or dispatch authority.
- Acceptance: exact first fields/encoding/digest/bounds, no core imports or IO in pure contracts, truthful future gates for shared-to-per-Task configuration history and EMPTY_OWNER_ONLY separation; independent decision review and ASCII/link/diff checks.
- Exclusions: persistence, queue, state provisioning, Task creation/dispatch/cancellation, owner/process changes, provider/Role/UI and new commands.
- Status: complete after independent decision review, for e1 assignment only. Actual canonical JSON/fixture digest compatibility and per-Task configuration predecessor requirements were checked. ASCII/link/diff checks passed; no application test or submission behavior is claimed. e2-e5 mechanisms remain separately gated. Initial supported read-only quota at `2026-10-25T09:38:29Z` for `/home/sr/codex-home` reported 70 percent five-hour and 95 percent weekly remaining, without a model turn.

## 47. M1-05e1 pure fixture submission request implementation

- Objective: implement only the independently accepted bounded opaque request envelope and deterministic payload/request digests, without submission or dispatch behavior.
- Baseline/worktree: develop `9d60982`; branch `feat/fixture-submission-contract`, worktree `../agent-harness-worktrees/fixture-submission-contract`.
- Ownership: worker owns new contracts/submission.py, additive exports, focused tests and contract reference; lead owns Git/status/design docs. An independent critic reviews the shared data boundary and opacity limits.
- Acceptance: exact e1 fields and pure validation from [the sequence](FIXTURE_SUBMISSION_SEQUENCE.md), before/after encoding byte caps, stable canonical digests, immutable round trips, no core/process/state imports or effects and all prior schemas preserved. An opaque matching object remains distinct from a validated fixture spec.
- Verification: focused negative/boundary/digest/import tests, locked sync, Ruff/format, both mypy modes, full pytest, wheel/sdist, source-external exact-lock contract smoke, additive schema/export preservation, ASCII/link/diff checks and independent review.
- Exclusions: catalog/queue, state provisioning, Task/Run/graph or Runtime owner/service/operator changes, providers, Roles and UI.
- Status: complete after independent shared-contract acceptance. Eight final focused tests, Ruff/format and both mypy modes (79 files) passed. The unchanged production source passed 923 full tests (287.94 s) before test-only equivalent ASCII escapes and one stronger digest assertion; independent review accepted final focused evidence for that delta. A redundant rerun stopped after 51 tests is not counted as full evidence. Wheel/sdist and source-external isolated opaque/genuine-fixture payload/hash/round-trip smoke passed with 55 applicable locked packages; all 68 prior schemas and 147 prior exports remain with one added model/export. Import checks load no core, executable fake provider, state or sqlite module. No catalog, Task or dispatch exists. Supported read-only quota at `2026-10-25T09:44:33Z` for `/home/sr/codex-home` reported 60 percent five-hour and 94 percent weekly remaining, without a model turn.

## 48. M1-05e2 standalone fixture submission catalog protocol

- Objective: specify owned opaque request/receipt retention and bounded fixed-watermark discovery before a backend, independently of Task/owner execution.
- Baseline/worktree: develop `25a5353`, including independently accepted e1 source `fd1243f`; branch `docs/fixture-submission-catalog`, worktree `../agent-harness-worktrees/fixture-submission-catalog`.
- Ownership: lead owns protocol/Git/status docs; an independent critic reviews persistent format, exact retry, capacity, index validation and cursor/recovery boundaries.
- Design: [Fixture Submission Catalog Protocol](FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md). Runtime-pinned format application_id 1096111180; 1024 immutable registrations; one request per Project/Task; exact original receipts and watermark pagination, with no claim/settlement or Task state.
- Acceptance: concrete fields/API/format/bounds/errors, before-materialization checks, atomic registration/receipt recovery and future authority limits; independent decision and explicit page-Runtime delta review, ASCII/link/diff checks.
- Status: complete after independent decision review. The e1 implementation prerequisite is met. No application test or catalog/Task behavior is claimed by this protocol-only slice; the standalone backend is subsequently accepted in section 49. Initial supported read-only quota at `2026-10-25T09:47:46Z` for `/home/sr/codex-home` reported 58 percent five-hour and 93 percent weekly remaining, without a model turn.

## 49. M1-05e2 standalone fixture submission catalog implementation

- Objective: implement the independently accepted [catalog protocol](FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md) as bounded opaque request/receipt retention and discovery, without Task or owner execution.
- Baseline/worktree: develop `39acde6`; branch `feat/fixture-submission-store`, worktree `../agent-harness-worktrees/fixture-submission-store`.
- Ownership: worker owns new state contracts/backend, additive lazy exports, focused tests/process helper and actual-header registry additions, plus implementation reference. Lead owns Git/status/design docs; an independent critic reviews this active persistence/recovery batch.
- Acceptance: exact original receipts/retry and scope/capacity precedence, one-transaction registration/head, pinned format/Runtime, stable watermark pages, bounded index/selected-row validation, real races/commit crashes and truthful opaque semantics. No Task creation, consumption or dispatch.
- Verification: focused failure/concurrency/crash/registry tests, locked sync, Ruff/format, both mypy modes, full pytest, wheel/sdist, source-external exact-lock catalog lifecycle smoke, old-schema/export preservation, ASCII/link/diff and independent review.
- Status: complete after independent persistence/recovery acceptance on 2026-10-25, resuming checkpoint `d303ac5`, final source `02b318b`. Review reproduced valid-ID index drift causing a false missing read and duplicate registration; the final protocol/backend globally bind all bounded small index identities with index_sha256 before any lookup/decision/page. This is a pre-acceptance format refinement with no migration. Lead probes also fixed raw parent PermissionError and oversized-integer timeout OverflowError with typed, chained/no-file regression evidence. Fifty-four focused catalog/header and 955 final-source full-suite tests (319.83 s), locked sync, Ruff lint/format, standard and non-incremental mypy (83 files), wheel/sdist, source-external isolated register/reopen/original-receipt/page/conflict smoke with all 47 applicable exact runtime pins, preservation of all 186 prior exports and 78 schemas, ASCII/link/diff checks and independent review passed. A pre-freeze 954-test run is not counted as final-source evidence. No Task preparation, facade, owner or dispatch behavior is added. The historical 8-percent pause is lifted by the fresh 98-percent reading in section 11.

## 50. M1-05e3a validated fixture submission facade protocol

- Objective: specify full fixture-spec and exact selected-configuration validation over the accepted catalog, separately from per-Task configuration-history preparation and dispatch.
- Baseline/worktree: develop `7414c3b`, including accepted e2 final source `02b318b`; branch `docs/fixture-submission-service`, worktree `../agent-harness-worktrees/fixture-submission-service`.
- Ownership: lead owns protocol/Git/status docs; an independent critic reviews pure/full-spec identity, source-read and filesystem boundaries and exact retry ordering.
- Design: [Fixture Submission Service Protocol](FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md). e3a is a lazy fixed-path catalog facade with an explicit read-only ConfigurationStore dependency. e3b remains separately gated on bounded history, owned mapping and partial-root/lock recovery; no existing empty owner may dispatch.
- Acceptance: exact API, structural spec/digest/scope validation, new-registration-only time eligibility, original receipt before source/clock on exact replay, selected source equality, safe fixed-file provisioning and root/file identity, typed failures and concrete behavioral acceptance; independent decision review and structural checks.
- Status: complete after independent decision and repository consistency review. Initial review found wall-clock rollback could invalidate exact retries; the revised ordering checks existing originals before any clock/source read. Direct e2 entries never acquire a durable validation marker and e3b must revalidate all spec/source/history facts at its own boundary. ASCII/local-link/diff checks passed; no application test or service behavior is claimed. The facade subsequently passed independent acceptance in section 51. Supported read-only quota at `2026-10-25T13:38:00Z` for `/home/sr/codex-work` reported 69 percent five-hour and 79 percent weekly remaining, without a model turn.

## 51. M1-05e3a validated fixture registration facade implementation

- Objective: implement the accepted [e3a protocol](FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md) over the e2 catalog and explicit source configuration reads, without Task preparation or dispatch.
- Baseline/worktree: develop `0e23e1f`; branch `feat/fixture-submission-service`, worktree `../agent-harness-worktrees/fixture-submission-service-impl`.
- Ownership: worker owns the new facade module, focused service tests/optional process helper and implementation reference. Lead owns Git/status/design docs; independent critic reviews path, source and retry boundaries.
- Acceptance: full structural canonical spec/scope/digest validation, exact original before clock/source, new-ID time/source eligibility, fixed safe catalog provisioning and root/file identity, typed errors, source-independent opaque inspection and no execution authority, with protocol failure evidence.
- Verification: focused service tests, locked sync, Ruff/format, both mypy modes, full pytest, wheel/sdist, isolated source-external exact-lock facade smoke, unchanged prior schemas/exports, ASCII/link/diff and independent risk review.
- Status: complete after independent risk acceptance, source `9f099b6`. Thirty-seven focused service and 992 final-source full-suite tests (730.91 s), locked sync, Ruff lint/format, standard and non-incremental mypy (85 files), wheel/sdist, source-external isolated genuine-spec registration/reopen/inspection at selected revisions 1/2 and original replay with unavailable source, all 47 applicable exact runtime pins, preservation of 196 prior exports/83 schemas, ASCII/local-link/diff and independent review passed. A lead probe reproduced serializer-warning leakage from escaped malformed input; defensive request/cursor dumps now suppress warnings and synthetic-marker regressions pass. Real path/mode/UID/replacement/source-boundary tests and concurrent facade registration passed. e3b history preparation, e4 dispatch ownership and e5 operator transport remain separately gated. Initial supported read-only quota at `2026-10-25T13:39:26Z` for `/home/sr/codex-work` reported 66 percent five-hour and 79 percent weekly remaining, without a model turn.

## 52. M1-05e3b fixture configuration preparation protocol

- Objective: specify bounded exact configuration-history projection into a derived, durably bound Task root, with restart recovery and a retained per-Task lease, without Task creation or dispatch.
- Baseline/worktree: develop `dc19ca0`; branch `docs/fixture-task-preparation`, worktree `../agent-harness-worktrees/fixture-task-preparation`.
- Ownership: lead owns protocol/Git/status docs; an independent critic reviews source/history bounds, mapping/binding, filesystem commit recovery and lock handoff to the future runner/Runtime.
- Design: [Fixture Task Preparation Protocol](FIXTURE_TASK_PREPARATION_PROTOCOL.md). Complete retained spec and source Project revisions 1..N plus selected snapshot are checked before Task writes. A versioned hash mapping, immutable file binding and ordered configuration CAS preserve partial prefixes. A synchronous context retains the child LocalOwnerLock after releasing the runner lock, so future execution can acquire its own runner lock under the Runtime lease.
- Acceptance: concrete API/result, strict 64-revision/16MiB bounds, exact source/target preflight, safe provisioning and stable identities, bounded pending-prefix/hard-link recovery, no configuration repair after execution facts appear, typed errors and actual crash/lease evidence requirements; independent decision and structural review.
- Status: complete after independent decision review. A disposable probe verified retained child LocalOwnerLock with runner-lock release/reacquisition. Source and target legacy IO limits remain explicit; ASCII/local-link/diff checks passed. No preparation implementation or new application test is claimed. Supported read-only quota at `2026-10-25T14:32:05Z` for `/home/sr/codex-work` reported 26 percent five-hour and 73 percent weekly remaining, without a model turn.

## 53. M1-05e3b fixture configuration preparation implementation

- Objective: implement the accepted [preparation protocol](FIXTURE_TASK_PREPARATION_PROTOCOL.md), with complete exact history, a durably bound derived root and a retained per-Task context, without Task creation or dispatch.
- Baseline/worktree: develop `b340641`; branch `feat/fixture-task-preparation`, worktree `../agent-harness-worktrees/fixture-task-preparation-impl`.
- Ownership: worker owns the new preparation module, focused test/process helper and implementation reference. Lead owns Git/status/design docs; independent critic is assigned to this same risk batch before implementation begins.
- Acceptance: all protocol source/target, bound/mapping, safe metadata/identity/link, pending-prefix/commit recovery and lease/runner-handoff criteria, actual process-crash and contention evidence, no source/Task/provider/Runtime mutation.
- Verification: focused failure/recovery tests, locked sync, Ruff/format, both mypy modes, full pytest, wheel/sdist, isolated exact-lock real-history/lease smoke, prior schema/export preservation, ASCII/link/diff and independent acceptance.
- Status: complete after independent risk acceptance. 1035 full-suite tests (338.92 s) passed on unchanged production source, followed by 59 final focused tests and required tools after test-only boundary additions. Locked sync, Ruff lint/format, both mypy modes (88 files), wheel/sdist, source-external exact-lock real-history preparation/reopen/offloaded-lease/runner-handoff smoke at selected revisions 1/2 with all 47 applicable runtime pins, unchanged 196 prior exports/83 schemas, ASCII/local-link/diff checks and independent acceptance passed. Early review caught fresh/recovery hard-link counts, execution companion adoption, empty target initialization before refusal and untyped resource errors; all have regression evidence. Supported read-only quota at `2026-10-25T14:57:49Z` for the current `/home/sr/codex-home` profile reported 98 percent five-hour and 84 percent weekly remaining, without a model turn. Required recovery/concurrency coverage and acceptance are complete; e4/e5 and product UI remain gated. The prior `2026-10-25T14:36:55Z` observation for `/home/sr/codex-work` was 17 percent five-hour and 71 percent weekly remaining.

## 54. M1-05e4a immutable fixture Runtime mode protocol

- Objective: define explicit immutable fixture-mode support in the standalone control journal, with fail-closed cross-mode compatibility and identity checks inside actual operation transactions, before any dispatch integration.
- Baseline/worktree: develop `7d0b811`; branch `docs/fixture-runtime-mode`, worktree `../agent-harness-worktrees/fixture-runtime-mode`.
- Ownership: lead owns protocol/Git/status docs; independent critic reviews mode/format compatibility, snapshot ordering and the data-journal versus process-authority boundary.
- Design: [Fixture Runtime Mode Protocol](FIXTURE_RUNTIME_MODE_PROTOCOL.md). Existing modes cannot convert or infer identity, default empty-owner entry remains unchanged, public schemas/exports are preserved, and e4b dispatch retention/e4c process-drain/e4d acceptance remain separately gated.
- Acceptance: exact constructor/property/metadata rules, per-operation transactional checks, bounded metadata, concurrent initialization/crash/error and unchanged empty-controller refusal evidence requirements; independent decision and structural checks.
- Status: complete after independent decision review. Exact mode/metadata compatibility, transaction-snapshot checks and separation from fixture recovery authority are accepted; ASCII/local-link/diff and status checks passed. Protocol only, no new application behavior or tests claimed. Supported read-only quota at `2026-10-25T15:22:19Z` for `/home/sr/codex-home` reported 56 percent five-hour and 77 percent weekly remaining without a model turn.

## 55. M1-05e4a standalone immutable fixture Runtime mode implementation

- Objective: implement the accepted [mode protocol](FIXTURE_RUNTIME_MODE_PROTOCOL.md) in the standalone control journal without a fixture controller, process or Task dispatch.
- Baseline/worktree: develop `f87afe6`; branch `feat/fixture-runtime-mode`, worktree `../agent-harness-worktrees/fixture-runtime-mode-impl`.
- Ownership: worker owns the existing SQLite control backend, new focused mode tests/optional process helper and implementation reference. Lead owns Git/status/protocol docs; independent critic is assigned to the same active risk batch.
- Acceptance: explicit immutable mode with preserved default behavior and prior schemas/exports, exact mode/runtime metadata inside every operation snapshot, fail-closed cross-mode/cached refusals, bounded metadata/error handling, actual initialization races/crashes and unchanged empty-controller refusal.
- Verification: focused failures/process evidence, required locked tools and both mypy modes, full pytest, wheel/sdist, source-external exact-lock two-mode/reopen/refusal smoke, prior schema/export and structural checks, independent risk acceptance.
- Status: complete after independent risk acceptance. 1103 final-source full-suite tests (335.54 s), 52 new mode tests and 159 combined focused control/mode/format/capacity/empty-owner tests, locked sync, Ruff lint/format, both mypy modes (89 files), wheel/sdist, source-external 47-pin two-mode lifecycle/reopen/original-replay/refusal smoke, unchanged 196 prior exports/83 schemas and structural checks passed. Review caught format-header validation remaining outside BEGIN; the complete header/metadata guard and deterministic ordering regression resolved it. Supported read-only quota at `2026-10-25T15:23:49Z` for `/home/sr/codex-home` reported 53 percent five-hour and 77 percent weekly remaining, without a model turn. e4b-d/e5 and Task cancellation remain gated.

## 56. M1-05e4b journal split and pure intent protocol

- Objective: define the first pure immutable dispatch-intent data contract and explicitly gate later journal persistence/integration before fixture-owner dispatch.
- Baseline/worktree: develop `9d688ce`; branch `docs/fixture-dispatch-journal`, worktree `../agent-harness-worktrees/fixture-dispatch-journal`.
- Ownership: lead owns protocol/Git/status docs; independent critic reviews exact fields/hash/mapping, pure dependency direction and authority limitations.
- Design: [Fixture Dispatch Sequence](FIXTURE_DISPATCH_SEQUENCE.md). e4b1 pins caller intent, original receipt, owner/control/START and configuration-history claims without IO, clock or execution permission. e4b2/3 must separately define durable attempts/observations, exact retained source/control binding, discovery/reconciliation, format and crash semantics.
- Acceptance: strict frozen model, complete canonical digest, existing preparation mapping interoperability, invented claims as data only, unchanged prior exports/schemas and exact implementation evidence requirements; no backend or process scope.
- Status: complete after independent decision review; ASCII/local-link/diff/status checks passed. No new application tests or behavior claimed. Supported read-only quota at `2026-10-25T15:42:42Z` for `/home/sr/codex-home` reported 29 percent five-hour and 73 percent weekly remaining without a model turn.

## 57. M1-05e4b1 pure fixture dispatch intent implementation

- Objective: implement the accepted [pure intent contract](FIXTURE_DISPATCH_SEQUENCE.md), binding internal caller/catalog/owner/configuration claims without IO, persistence or execution authority.
- Baseline/worktree: develop `38a4f95`; branch `feat/fixture-dispatch-intent`, worktree `../agent-harness-worktrees/fixture-dispatch-intent`.
- Ownership: worker owns new state/dispatch.py, focused tests and contract reference. Lead owns Git/status/protocol docs; independent critic is assigned to this same active shared-contract batch.
- Acceptance: exact strict/frozen/UTC fields, fixture opt-in, Runtime and derived Task-root mapping, full canonical digest, actual preparation interoperability, inactive import/construction and preserved prior schemas/exports.
- Verification: focused and full tests, locked tools/both mypy modes, wheel/sdist, source-external exact-lock preparation/intent smoke and structural checks, independent acceptance.
- Status: complete after independent shared-contract acceptance. 6 focused and 1109 final-source full-suite tests (332.16 s), locked sync, Ruff lint/format, both mypy modes (91 files), wheel/sdist, source-external exact-lock preparation/intent interoperability at selected revisions 1/2 with 47 applicable runtime pins, prior 196 exports/83 schemas and structural checks passed. No journal or execution authority is added. Supported read-only quota at `2026-10-25T15:44:55Z` for `/home/sr/codex-home` reported 26 percent five-hour and 73 percent weekly remaining without a model turn. e4b2/3 journal/storage integration and e4c/d execution remain gated.

## 58. M1-05e4b2a immutable dispatch-intent retention protocol

- Objective: specify bounded immutable intent/original-receipt retention before separately reviewed observations and source/control/Task integration.
- Baseline/worktree: develop `9e20b43`; branch `docs/dispatch-intent-storage`, worktree `../agent-harness-worktrees/dispatch-intent-storage`.
- Ownership: lead owns protocol/Git/status docs; independent critic reviews port/model/format identity, exact replay, bounded small-index integrity and data-versus-authority boundaries.
- Design: [Intent Retention Protocol](DISPATCH_INTENT_STORAGE_PROTOCOL.md). 1024 originals, strict ID/Task/submission uniqueness, clock-independent original replay, bounded watermark discovery, indexed false-absence defense and proposed unique format; no execution or mutable observation state.
- Acceptance: exact API/schema/encoding, atomic registration/initialization and concurrency/crash/error evidence requirements, prior-schema/header compatibility, independent decision and structural checks.
- Status: complete after independent decision review. Exact model/port/format/index encoding, original replay, data/authority boundaries and required concurrency/crash/error evidence are accepted. The non-blocking pagination clarification now explicitly pins first-page head, refuses future watermarks and emits a cursor only when more rows remain. ASCII/local-link/diff/status checks passed; no backend or new application test is claimed. Supported read-only quota at `2026-10-25T15:56:11Z` for `/home/sr/codex-home` reported 11 percent five-hour and 70 percent weekly remaining without a model turn. The subsequent supported `2026-10-25T15:57:43Z` reading reported 9 percent five-hour and 70 percent weekly. The active review finished; development is paused with no backend assignment. Resume only with fresh supported quota above 10 percent or explicit policy change.


## 59. M1-05e4b2a immutable dispatch-intent retention implementation

- Objective: implement the accepted standalone [retention protocol](DISPATCH_INTENT_STORAGE_PROTOCOL.md), preserving original internal claims and receipts without execution authority.
- Baseline/worktree: develop `fa17969`; branch `feat/dispatch-intent-storage`, worktree `../agent-harness-worktrees/dispatch-intent-storage-impl`.
- Ownership: worker owns direct dispatch additions, new SQLite backend, focused/process tests, actual-header registry and implementation reference; lead owns Git/status/protocol docs; independent critic reviews persistence risks before acceptance.
- Acceptance: strict complete revalidation, original replay/conflict/capacity ordering, exact scoped uniqueness, bounded payload/index integrity and watermark discovery, owned schema/header compatibility, sanitized failures, actual concurrency and commit-crash recovery. Existing intent schema, package exports, stores and dependencies remain unchanged.
- Verification: focused/full tests, locked tools and both mypy modes, wheel/sdist, source-external exact-lock lifecycle/pagination/refusal/reopen smoke, preserved schemas/exports, structural checks and independent acceptance.
- Status: complete after independent persistence-risk acceptance. 66 final focused tests and 1146 full-suite tests (467.21 s) on unchanged production source, locked sync, Ruff lint/format, both mypy modes (94 files), wheel/sdist, source-external isolated lifecycle/pagination/refusal/reopen smoke with all 47 exact runtime pins, preserved 196 public exports/83 schemas and original intent schema, structural checks and independent persistence-risk acceptance passed. The final deterministic checksum-test correction is test-only and passed the final focused/tool checks after the full suite. Review fixed whitespace normalization of both DDL sides and a hidden foreign-object wildcard; malformed schema, receipt/index corruption, process exits and conflicting scopes have regressions. Observation/recovery semantics, store integration and fixture owner/dispatch remain separately gated.


## 60. M1-05e4b2b caller-reported fixture observations protocol

- Objective: specify immutable runner-return reports with separate observer identity, preserving original intent/receipt and no Task, settlement or retry authority.
- Baseline/worktree: develop `02a2a70`; branch `docs/dispatch-observations`, worktree `../agent-harness-worktrees/dispatch-observations`.
- Ownership: lead owns protocol/Git/status docs; independent critic reviews semantics, exact models/port, original-context binding, format compatibility, bounds and failure evidence.
- Design: [Observation Protocol](DISPATCH_OBSERVATION_PROTOCOL.md). Pure runner claim interoperability, complete embedded original, separate observer, 1024 reports/64 per intent, exact replay and context conflicts, filtered watermark paging, separate proposed format and bounded index.
- Acceptance: caller-report limits and absence ambiguity, exact model/encoding/API/format/replay/capacity/concurrency/crash requirements, independent decision and structural checks. No application behavior is claimed by this documentation-only slice.
- Status: complete after independent decision review. Exact caller-return data/observer binding, original/context integrity, replay/capacity/filtering/format and failure evidence are accepted. ASCII/local-link/diff checks passed; no application test or observation behavior is claimed. Standalone pure model/backend implementation is next; e4b3 actual-fact integration and e4c owner/dispatch remain gated.


## 61. M1-05e4b2b caller-reported fixture observations implementation

- Objective: implement the accepted [observation protocol](DISPATCH_OBSERVATION_PROTOCOL.md), retaining original intent context and separately identified observer/runner-return claims without Task or replay authority.
- Baseline/worktree: develop `fa33f84`; branch `feat/dispatch-observations`, worktree `../agent-harness-worktrees/dispatch-observations-impl`.
- Ownership: worker owns new direct pure observation models, standalone SQLite backend, focused/interoperability/process tests, actual-header registry and implementation reference. Lead owns Git/status/protocol docs; independent critic reviews persistence and report semantics.
- Acceptance: every protocol model/encoding, original-context binding, replay/conflict/both-capacity ordering, filtered watermark/bounded global-index and selected-payload requirement, exact owned format and sanitized time/resource/crash/concurrency evidence. No accepted schema/backend/runner, package export or dependency changes.
- Verification: focused/full tests, locked tools/both mypy modes, wheel/sdist, isolated source-external exact-lock lifecycle/filtering/refusal/reopen smoke, preserved prior schemas/exports, structural and independent persistence-risk checks.
- Status: complete after independent persistence-risk acceptance. 67 focused and 1189 final-source full-suite tests (418.95 s), locked sync, Ruff lint/format, both mypy modes (99 files), wheel/sdist, isolated source-external report lifecycle/filtering/context/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas and all 6 prior direct dispatch schemas, structural checks and independent persistence-risk acceptance passed. Receipt sequence, summary-filter agreement, per-intent read/reopen capacity and exact quoted DDL comparison have regressions; the interrupted pre-correction full suite is not evidence. No e4b3 actual-fact integration or e4c owner/dispatch is enabled.

## 62. F04 case-sensitive dispatch-intent owned DDL validation

- Objective: reject case-only changes inside quoted SQL CHECK literals rather than accepting altered owned constraints through whole-DDL uppercasing.
- Baseline/worktree: develop `fa33f84`; branch `fix/dispatch-intent-ddl-literals`, worktree `../agent-harness-worktrees/dispatch-intent-ddl-literals`.
- Ownership: dedicated worker owns only sqlite_dispatch_intents.py and its focused test; lead owns Git/reference/status docs and integration; independent critic verifies exact-format refusal and unchanged valid format.
- Evidence: a disposable SQLite writable_schema probe changed typeof(intent_id)='text' to 'TEXT'; reopen/list accepted it and valid registration then failed. This is the same literal-comparison mechanism corrected in the separate observation implementation, not a new format or migration.
- Acceptance: whitespace-normalized case-sensitive generated DDL comparison, actual malformed CHECK-literal refusal on reopen/existing operations without mutation, preserved valid initialization/replay and version1/app ID1096111181.
- Verification: focused checks first, then merge accepted observation source into this topic before one final combined full suite/tools; isolated wheel smokes and prior-schema preservation, structural and independent review.
- Status: complete after independent acceptance on combined checkpoint `f84ff50` (source `aaf3906`). 113 combined focused and 1193 final-source full-suite tests (357.37 s), Ruff/format, both mypy modes (99 files), wheel/sdist, both source-external 47-pin lifecycle smokes, unchanged 196 exports/83 public plus 6 direct schemas and structural checks passed. Four targeted F04 regressions passed independent review. The complete valid v1 format remains unchanged; altered quoted literals are refused before use. Development is quota-paused after the supported 8-percent reading recorded above; no next task starts.


## 63. M1-05e4b3a historical control-fact protocol

- Objective: read selected owner/command facts at an exact retained global revision before integration, without replacing history with a current head.
- Baseline/worktree: develop `99ec36c`; branch `docs/dispatch-fact-integration`, worktree `../agent-harness-worktrees/dispatch-fact-integration`.
- Ownership: lead owns protocol/Git/status docs; explorer maps existing read APIs; independent critic reviews global/entity identity, bounded selected history, transaction snapshots and authority limits.
- Design: [Historical Control Facts](RUNTIME_CONTROL_HISTORY_PROTOCOL.md). One optional direct-module read port/model pair and backend method, unchanged v1 format/exports; selected generation/command are independent retained facts, not a historical head or a fence.
- Acceptance: exact additive API/models, one-transaction semantics, bounded selected chains/receipt validation, strict input/errors, preservation requirements and decisive implementation evidence.
- Status: complete after independent decision re-review. The selected-chain provenance refinement requires expected_revision + 1 to match every selected row's global revision, including post-cutoff history. Exact models/port, bounded transaction lookup and data/authority limits are accepted. ASCII/local-link/diff checks passed; no application test or history behavior claimed.


## 64. M1-05e4b3a historical control-fact implementation

- Objective: implement the accepted [historical control read](RUNTIME_CONTROL_HISTORY_PROTOCOL.md), retaining global-cutoff facts without historical-head or dispatch authority.
- Baseline/worktree: develop `14fa1aa`; branch `feat/runtime-control-history`, worktree `../agent-harness-worktrees/runtime-control-history`.
- Ownership: worker owns the new direct history module, additive SQLite method, focused tests and implementation reference. Lead owns Git/status/protocol docs; independent critic reviews the persistence/read boundary.
- Acceptance: exact models/optional port, single transaction, selected full-chain and global/expected provenance checks, cutoff/absence semantics, strict inputs, no-write evidence and unchanged old exports/models/formats/write behavior.
- Verification: focused/full pytest, locked tools/both mypy modes, wheel/sdist, source-external exact-lock lifecycle/history/refusal/reopen smoke, prior-schema/export preservation, structural checks and independent risk acceptance.
- Status: complete after independent persistence-risk acceptance. 84 combined focused and 1212 frozen full-suite tests (380.81 s), locked sync, Ruff lint/format, both mypy modes (101 files), wheel/sdist, source-external two-mode history/lifecycle/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas plus prior direct-module schemas, structural checks and independent persistence-risk acceptance passed. Full source/tests stayed frozen; no actual-fact binding, report verification or dispatch is claimed.


## 65. M1-05e4b3b validated fixture intent-binding protocol

- Objective: bind actual retained catalog/configuration/preparation and historical owner/START facts before immutable intent retention, without dispatch.
- Baseline/worktree: develop `14fa1aa`; branch `docs/fixture-intent-binding`, worktree `../agent-harness-worktrees/fixture-intent-binding`.
- Ownership: lead owns protocol/Git/status docs; independent critic checks actual-store feasibility, context lifetime, immutable replay and authority limits.
- Design: [Validated Intent Binding](FIXTURE_INTENT_BINDING_PROTOCOL.md). A synchronous context composes unchanged preparation and retention with exact historical control facts; it preserves the original and retained child lease without a new format, validation marker or runner call.
- Acceptance: exact before-IO/order/identity/preparation/control/cleanup rules, conflicts and recovery, implementation evidence and independent decision review. The e4b3a implementation must independently pass before assignment.
- Status: complete after independent decision review. Both original-intent lookups must agree and preparation comparisons are enumerated exactly. Structural checks pass; no application test or binding behavior is claimed.


## 66. M1-05e4b3b validated fixture intent-binding implementation

- Objective: implement the accepted [binding context](FIXTURE_INTENT_BINDING_PROTOCOL.md) over actual retained preparation/control facts without dispatch.
- Baseline/worktree: develop `767b26e`; branch `feat/fixture-intent-binding`, worktree `../agent-harness-worktrees/fixture-intent-binding-impl`.
- Ownership: worker owns the new binding module, focused/process tests and implementation reference. Lead owns Git/status/protocol docs; independent critic checks shared identities, resource lifetime and recovery.
- Acceptance: strict entry gate, explicit fixture mode, consistent originals and historical owner/START, complete preparation/spec binding, retained original and context lease, sanitized errors/cleanup, exact recovery and no execution.
- Verification: focused/full tests, locked tools/both mypy modes, build/isolated exact-lock binding smoke, preservation/structural checks and independent risk acceptance.
- Status: complete after independent risk acceptance. 147 combined focused and 1235 frozen combined full-suite tests (425.43 s), locked sync, Ruff lint/format, both mypy modes (103 files), wheel/sdist, source-external real binding/replay/refusal/lease smoke at selected revisions 1/2 with 47 exact runtime pins, unchanged prior package exports/schemas and direct-module schemas, structural checks and independent risk acceptance passed. The initial combined run had 1234 passes and one existing readiness-file race failure; isolated evidence and the independently reviewed atomic helper publication fix (38 empty-owner tests) precede the final green combined run. No report audit or dispatch is enabled.


## 67. M1-05e4b3c fixture observation fact-audit protocol

- Objective: match retained reports to exact fixture Task/Run facts and journal closure without claiming transient status truth or retry authority.
- Baseline/worktree: develop `767b26e`; branch `docs/fixture-observation-audit`, worktree `../agent-harness-worktrees/fixture-observation-audit`.
- Ownership: lead owns protocol/Git/status docs; independent critic checks closure trust, historical/current distinction, exact immutable inputs and read-only scope.
- Design: [Observation Fact Audit](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md). Read an existing report within an existing live binding context; return JOURNAL_CLOSURE, SCOPED_REVISIONS or CALLER_REPORT_ONLY with exact support limits. Later Run revisions may exceed a closed Task's pinned revision but must preserve the specified fixture pins.
- Acceptance: exact models/port reads/optional BUSY ports, immutable initial/selected/pinned facts, historical observer identity, closure verification and no-write/error/evidence requirements. Binding implementation acceptance is a prerequisite before assignment.
- Status: complete after independent decision re-review. Added missing claimed/pinned Run Task-input and static execution-pin checks, narrowed IO claims and made execution ports optional for BUSY. Structural checks pass; no application test or audit behavior is claimed.

## 68. M1-05e4b3c fixture observation fact-audit implementation

- Objective: implement the accepted [observation audit protocol](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md), matching retained reports to exact fixture revisions and journal-verified closure without transient-status or execution authority.
- Baseline/worktree: develop `4b12b88`; branch `feat/fixture-observation-audit`, worktree `../agent-harness-worktrees/fixture-observation-audit-impl`.
- Ownership: worker owns the new audit module, focused tests/helpers and implementation reference. Lead owns Git/status/protocol docs; independent critic reviews exact historical identities, closure trust, read-only scope and evidence.
- Acceptance: strict pre-IO fixture/input gates, live validated binding, complete normalized original/report/observer matching, exact initial/claimed/closure revision and immutable pins, real TaskStore closure verification, caller-only BUSY/transient status limits, sanitized errors and no new writes/execution.
- Verification: focused/full tests, locked tools/both mypy modes, wheel/sdist, source-external exact-lock bound/report/closure audit smoke, prior-schema/export/source preservation, structural checks and independent risk acceptance.
- Status: complete after independent risk acceptance. 47 focused and 1282 frozen full-suite tests (364.63 s), locked sync, Ruff lint/format, both mypy modes (105 files), wheel/sdist, source-external installed-wheel real binding/report/closure/BUSY/refusal smoke at selected revisions 1/2 with all 47 exact runtime pins, preserved 203 package exports/85 schema exposures (including Runtime), 117 prior direct schemas and all 49 existing source files, structural checks and independent acceptance passed. The smoke environment contains development helpers. Source/tests stayed frozen through final verification; a stopped preliminary run is not counted. The initial supported read-only quota at `2026-10-26T07:49:48Z` for `/home/sr/codex-work` was 97 percent five-hour and 99 percent weekly remaining, actual 300/10080-minute windows, without a model turn. Combined e4b3 integration and e4c/d dispatch remain separately gated.


## 69. M1-05e4b3 fixture journal integration acceptance

- Objective: independently accept actual catalog/preparation/control/intent/report integration over the accepted e4b3a-c slices, without owner or dispatch authority.
- Baseline/worktree: develop `bb059a0`; branch `docs/fixture-journal-integration-acceptance`, worktree `../agent-harness-worktrees/fixture-journal-integration-acceptance`.
- Ownership: lead owns documentation/Git; independent critic checks the composed source/evidence and remaining authority limits.
- Criteria: [Fixture journal integration acceptance](M1_05_E4B3_ACCEPTANCE.md), including actual immutable originals and preparation, distinct historical observers, exact scoped revision/closure support, immutable retention/recovery/lifetime and honest report boundaries.
- Verification: reuse frozen 1282-test/locked-tool/build/installed-wheel evidence from unchanged accepted source; check source/test/lock equality, ASCII/local links/diff and independent integration acceptance. No new application run is claimed by this documentation-only batch.
- Status: complete after independent combined integration acceptance. Source/tests/lock/toolchain remain identical to `bb059a0`/accepted audit `2231ff6`; the frozen 1282-test and installed-wheel evidence remains valid. ASCII/local-link/diff and source/test/lock equality checks passed; no new application run is claimed for this documentation-only batch. Initial supported read-only `account/rateLimits/read` at `2026-10-26T08:22:16Z` for `/home/sr/codex-work` reported 57 percent five-hour and 93 percent weekly remaining, actual 300/10080-minute windows, without a model turn. e4c/d owner/dispatch remain separately gated.


## 70. F05 whole-fixture-run cancellation drain

- Objective: retain the fixture runner lock through all owned work when the caller cancels, before e4c owner/controller design depends on that lifetime.
- Baseline/worktree: develop `43c9739`; branch `fix/fixture-task-cancellation-drain`, worktree `../agent-harness-worktrees/fixture-task-cancellation-drain`.
- Evidence: a disposable real graph-node probe blocked `_create_task` in `asyncio.to_thread`; outer cancellation returned and `.agent-harness-fixture-task.lock` was reacquirable while that thread remained pending. Releasing the event allowed the original Task write to finish afterward. The probe used no live provider or owner process.
- Ownership: worker owns the narrow Task runner wrapper, new cancellation tests and runner-reference cancellation section; lead owns Git/status docs; independent critic reviews lifetime, repeated cancellation, callback/error and existing behavior preservation.
- Acceptance: an owned shielded whole run, internal cooperative cancellation without mutating caller events, drain before lock release/CancelledError propagation, deterministic real early/late write and final-observation lifetime, repeated cancellation, adapter-stage cleanup, no late writes after caller completion and compatible ordinary returns/errors/BUSY. No Runtime STOP, hard-stop guarantee or Task cancellation closure is introduced.
- Verification: focused runner/bridge/cancellation checks, locked tools/both mypy modes, frozen full tests, wheel/sdist, external exact-lock cancellation/lock/re-entry smoke, unchanged schemas/exports/formats and structural checks plus independent risk acceptance.
- Status: complete after independent lifetime-risk acceptance. 10 new cancellation cases, 134 frozen focused tests (172.95 s) and 1292 frozen full-suite tests (385.22 s), locked sync, Ruff lint/format, both mypy modes (106 files), wheel/sdist, external installed-wheel real blocked-write/BUSY/cancel/drain/re-entry smoke with all 47 exact runtime pins, preserved 203 exports/85 package schema exposures/118 direct schemas and the other 49 production source files, structural checks and independent acceptance passed. Source/tests stayed frozen through final checks. Draft review identified cleanup-window cancellation suppression and a queued-start source-event race; both have direct regressions. Initial supported read-only quota at `2026-10-26T08:31:13Z` for `/home/sr/codex-work` was 47 percent five-hour and 92 percent weekly remaining, actual 300/10080-minute windows, without a model turn. No Runtime owner/STOP, hard-stop or Task cancellation closure is added; the e4c protocol worktree remains clean pending its next design batch.


## 71. M1-05e4c1 fixed fixture Runtime resource protocol

- Objective: pin actual Runtime source/catalog/control/intent/report paths before owner/process/dispatch code depends on arbitrary injected ports.
- Baseline/worktree: develop `89b33e4`; branch `docs/fixture-owner-dispatch-protocol`, worktree `../agent-harness-worktrees/fixture-owner-dispatch-protocol`.
- Ownership: lead owns protocol/status docs/Git; independent critic reviews existing-format adoption refusal, path identity/safety, source wiring, lifecycle and authority limits.
- Design: [Fixture Runtime resource binding](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md), first e4c1 read-only existing-resource factory; separate e4c2 ownership/process and e4c3 dispatch/live-check/drain protocols remain required.
- Acceptance: exact direct API/fixed paths, strict pre-IO gates, all-files header/safety preflight before constructors, root/file identity revalidation, explicit fixture mode and fixed configuration source, no provisioning/logical mutation or authority, concrete implementation evidence and independent decision review.
- Status: complete after independent decision review. Actual fixed paths, source/binder interfaces and format header identities were checked; all-file preflight prevents ordinary constructor adoption. Replacement checks are explicitly checkpointed and do not promise to remove same-UID namespace TOCTOU. Source/tests/lock are unchanged; ASCII/local-link/diff checks passed. No new application test or factory behavior is claimed. Initial supported read-only `account/rateLimits/read` at `2026-10-26T09:00:34Z` for `/home/sr/codex-work` reported 19 percent five-hour and 87 percent weekly remaining, actual 300/10080-minute windows, without a model turn. Factory implementation is next; owner and dispatch remain separately gated.


## 72. M1-05e4c1 fixed fixture Runtime resource implementation

- Objective: compose existing fixed configuration/control/catalog/intent/observation databases and accepted preparer/binder without provisioning or execution authority.
- Baseline/dependencies: develop `afd0dde`; accepted e4b3 data integration, F05 cancellation drain and [e4c1 protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md).
- Ownership: lead owns Git and existing status documents; worker owns new runtime/fixture_resources.py, its focused unit tests and implementation reference. Worktree `../agent-harness-worktrees/fixture-runtime-resources-impl`, branch `feat/fixture-runtime-resources`.
- Acceptance: every protocol implementation-evidence item, including before-constructor all-file preflight, strict inputs, owned safe paths/header identities, replacement refusal, fixed concrete wiring and actual accepted binding/report interoperability at source revisions 1/2. Existing schemas/exports/formats remain unchanged.
- Verification: focused and frozen full tests, locked sync/Ruff/both mypy modes, wheel/sdist, external exact-lock real open/validate/refusal/interoperability smoke, preservation/structural checks and independent filesystem/composition review.
- Boundaries: no provisioning/repair, owner or preparation lock acquisition, Task/Run/provider/process/clock execution, new command or dispatch authority. Existing backend transaction IO and same-UID checkpointed namespace limits remain explicit.
- Status: complete after independent filesystem/composition acceptance, source `3ab92b0`. Forty focused and 1332 frozen full-suite tests (431.75 s), locked sync, Ruff lint/format, standard and clean mypy (108 files), wheel/sdist, source-external real fixed-root preparation/binding/BUSY observation audit at selected source revisions 1/2, all 47 exact locked runtime pins, preservation of 203 exports/85 public schema exposures/118 direct schemas and all 50 prior source files, structural checks and independent review passed. Code/tests remained frozen through final checks. Real busy/root-replacement probes and retained-root disappearance regression passed; no owner or dispatch is added. Initial supported read-only quota at `2026-10-26T09:11:44Z` for `/home/sr/codex-home` reported 98 percent five-hour and 100 percent weekly remaining, actual 300/10080-minute windows, without a model turn.


## 73. M1-05e4c2 fixture owner process protocol

- Objective: define a separate fixed-resource fixture-mode owner process and current control lifecycle before dispatch integration.
- Baseline/dependency: develop `e895c50`, accepted e4c1 resource factory plus existing local lock/process and control-journal contracts. Existing EMPTY_OWNER_ONLY policy remains unchanged.
- Ownership: lead owns documentation/Git in `../agent-harness-worktrees/fixture-owner-process-protocol`, branch `docs/fixture-owner-process`; independent critic checks process/lifetime/authority decisions.
- Design: [fixture owner process protocol](FIXTURE_OWNER_PROCESS_PROTOCOL.md). Explicit fixture opt-in, fixed existing resources, launch identity continuity, installed isolated child, lease/generation/current-control guards, bounded discovery and STOP, no dispatch and no abandoned-fixture takeover. Empty intent/report journals gate START; e4c3 must separately replace that gate before execution.
- Verification: actual source/API/transition review, ASCII/local-link/diff and independent decision review; no new application test or process implementation is claimed.
- Status: complete after independent decision review. Actual resource/control/list/process APIs, CAS receipt/budget/deadline/STOP semantics, no-nonterminal-takeover and checkpointed empty-journal limits passed review. Source/tests/lock/toolchain are unchanged; structural ASCII/local-link/diff checks passed. No application test or process implementation is claimed. Supported read-only quota at `2026-10-26T09:31:21Z` for `/home/sr/codex-home` reported 67 percent five-hour and 95 percent weekly remaining, actual 300/10080-minute windows, without a model turn.


## 74. M1-05e4c2 fixture owner process implementation

- Objective: implement the independently accepted control-only fixture owner over fixed existing resources, without Task dispatch or abandoned recovery.
- Baseline/dependency: develop `0005e0d`, accepted [e4c2 protocol](FIXTURE_OWNER_PROCESS_PROTOCOL.md), e4c1 factory and local control/ownership primitives.
- Ownership: lead owns Git/status documents/preservation; worker owns new runtime/fixture_owner.py, unit/process tests and implementation reference. Worktree `../agent-harness-worktrees/fixture-owner-process-impl`, branch `feat/fixture-owner-process`.
- Acceptance: all protocol implementation evidence, including actual installed subprocess lifecycle, parent-child resource identity continuity, lease/current-process/generation guards, same/different START races, bounded discovery/STOP, failure/crash/signal/deadline cases and conservative prior-owner/history refusal.
- Verification: focused and frozen full tests, locked sync/Ruff/standard and clean mypy, wheel/sdist, source-external exact-lock actual process smoke, old schema/export/format/source preservation, structural checks and independent process/lifetime/authority review.
- Boundaries: no provisioning, execution/Task/report mutation, live providers, automatic fixture takeover, new operator command or e4c3 dispatch authority; existing EMPTY_OWNER_ONLY policy is unchanged.
- Status: complete after 39 focused and 1371 frozen full-suite tests (360.72 s), locked sync, Ruff lint/format, standard and clean mypy (110 files), wheel/sdist, source-external runtime-only installed-wheel lifecycle/replay/restart/refusal with 47 exact locked pins, preservation of 203 package exports/85 public schema exposures/118 prior direct schemas and all 51 prior source files, structural checks and independent process/lifetime/authority acceptance. Source/tests/toolchain remained frozen through final checks. Review found late bound STOPPING confirmation incorrectly attempted expiry; the exact retained proof path and regression now pass. Independent probes cover early STOP before READY and defensive escaped-command pre-IO gates. Resumed the existing draft on 2026-10-27 after supported read-only `account/rateLimits/read` at `2026-10-27T20:51:39Z` for `/home/sr/codex-work` reported 98 percent five-hour and 27 percent weekly remaining, actual 300/10080-minute windows, without a model turn. e4c3 dispatch/live-check/drain, e4d acceptance, e5 transport and M1-05f remain gated.


## 75. M1-05e4c3 integration sequence and e4c3a existing Task resource protocol

- Objective: define safe existing per-Task reads before dispatch/restart decisions can depend on Task closure, and separate owned-visit/process-drain integration into explicit subsequent gates.
- Baseline/worktree: develop `66763d2`; branch `docs/fixture-dispatch-protocol`, worktree `../agent-harness-worktrees/fixture-dispatch-protocol`.
- Ownership: lead owns protocol/status docs/Git; read-only explorer traced actual owner/runner/binding/audit/store boundaries; independent critic checks the exact filesystem/composition contract and downstream scope limits.
- Design: [integration sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md), with the exact [e4c3a existing Task resource protocol](FIXTURE_TASK_RESOURCES_PROTOCOL.md) as the only implementation assignment gate. e4c3b owned visit and e4c3c installed owner/discovery/STOP need their own concrete protocols after accepted prerequisites.
- Acceptance: strict live preparation handle, exact fixed five business files, all-file/header/safety preflight before constructors, retained context/identity checks, no checkpoint/resource initialization or logical record write, honest SQLite/TOCTOU limits and preserved APIs/formats.
- Verification: source/API review, structural ASCII/local-link/diff and source/test/lock/toolchain equality; independent decision acceptance. No new application behavior or test is claimed.
- Status: complete after independent decision review of sequence and exact e4c3a contract. Actual source/API/format/lifetime/error boundaries, unchanged source/tests/lock/toolchain and structural ASCII/local-link/diff checks passed. No new application test or implementation is claimed. Supported read-only `account/rateLimits/read` at `2026-10-27T21:13:09Z` for `/home/sr/codex-work` reported 71 percent five-hour and 23 percent weekly remaining, actual 300/10080-minute windows, without a model turn.

## 76. M1-05e4c3b owned fixture visit protocol

- Objective: define one owned asynchronous visit of an already bound original through the existing runner, with live admission at visit start, before fake adapter execution and before each simulated action, without introducing DISPATCHED-without-receipt states or fabricated receipts.
- Baseline/worktree: develop `597b91a`; branch `docs/fixture-owned-visit`, worktree `../agent-harness-worktrees/fixture-owned-visit-protocol`.
- Ownership: lead owns protocol/status docs/Git; read-only explorer mapped runner/bridge/fake/binding/audit/owner/lock boundaries; independent critic (decision mode) checked claims against actual source.
- Design: [owned visit protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md). Admission latch over the caller-retained Runtime lease and live control head with the audit observer predicate; fixed fake adapter wrapper and exact-plan authorizer that convert closed admission into the fake adapter's own cooperative cancellation; one shielded offload primitive; same-owner originals only; caller-supplied unused observation IDs; e4c3a handle for audit.
- Accepted consequences: a STOP or failed admission after mark closes the Task CANCELLED through the genuine fake receipt (overlaps open M1-05f); a persistent transient control BUSY at boundaries 2/3 has the same effect; prior-generation unresolved originals stay unresolved.
- Verification: source/API review, structural ASCII/local-link/diff and source/test/lock/toolchain equality; independent decision acceptance. No application behavior or test is claimed.
- Status: complete after independent decision review. The first draft was rejected (detachable boundary-1/boundary-3 offloaded checks, registration lost-wakeup, deferred authorizer event set, unrecorded consequences, observer predicate mismatch); the revision was approved, with two non-blocking clarifications applied. Implementation waits for e4c3a acceptance; e4c3c, e4d, e5 and M1-05f remain gated.

## 77. M1-05e4c3a existing fixture Task resource implementation

- Objective: implement the accepted [e4c3a protocol](FIXTURE_TASK_RESOURCES_PROTOCOL.md) so audits and the later visit read existing per-Task business stores without letting constructors initialize absent or empty files.
- Baseline/worktree: develop `597b91a`; branch `feat/fixture-task-resources`, worktree `../agent-harness-worktrees/fixture-task-resources-impl`. Resumed and rewrote an interrupted uncommitted draft.
- Ownership: worker (Sonnet high, risk-area ladder) owns the new module, focused tests and [implementation note](FIXTURE_TASK_RESOURCES.md); lead owns status docs/Git; independent critic (Opus medium) accepts.
- Acceptance: strict gates before IO, all-file/companion/header preflight before constructors, retained identity Conflict, live preparation context on every access, propagated preparation/storage errors, no checkpoint/driver/lock, real closure audit through the handle's ports.
- Status: complete after independent acceptance. 137 focused tests (the last case added test-only after review to cover the canonical-root check), 1507 full-suite tests (475.13 s, before that addition), locked sync, Ruff lint/format, standard and clean mypy (112 files), wheel/sdist, source-external installed-wheel smoke at revisions 1/2 with 47 exact runtime pins, unchanged 203 exports/85 public schema exposures/prior source files and structural checks passed. Reviewer reran focused/lint/type checks and filesystem probes; mutation probes confirm the companion, header, identity, live-handle, conflict and canonical-root checks are tested.

## 78. M1-05e4c3c installed fixture owner dispatch protocol

- Objective: integrate the e4c3b visit into the installed e4c2 owner with bounded discovery, one dispatch lane, STOP admission closure, complete drain and honest failure paths, without restart over retained history.
- Baseline/worktree: develop `4a9bb6b`; branch `docs/fixture-installed-dispatch`, worktree `../agent-harness-worktrees/fixture-installed-dispatch-protocol`.
- Ownership: lead owns protocol/status docs/Git; read-only explorer mapped owner loop, child launch, discovery stores, caps and restart behavior; independent critic (decision mode) checked claims against source.
- Design: [owner dispatch protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md). Synchronous owner loop plus one worker thread owning its event loop and executor; deterministic intent/observation IDs; in-memory ledger with counted/uncounted retries and parking; BEGIN_STOP, close, drain, then CONFIRM_STOP budget from drain end; signal/failure drain before REQUIRE_RECOVERY and lease release; owner `control_lock` around its own control calls.
- Sequencing: the empty-journal START gate is kept; a new e4c4 gate (retained-history restart and abandoned-generation recovery) is required before e4d, and the [integration sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md) table is updated.
- Status: complete after independent decision review; first draft rejected (unamended contradiction with the e4c2 gate-replacement text, discovery BUSY forcing recovery, undefined retry accounting), revision approved with three text fixes applied. Implementation waits for e4c3b acceptance.

## 79. M1-05e4c3b owned fixture visit implementation

- Objective: implement the accepted [owned visit protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md) with its two lead amendments.
- Baseline/worktree: develop `6df0a25`, fast-forwarded to `4a9bb6b` after the amendments; branch `feat/fixture-owned-visit`, worktree `../agent-harness-worktrees/fixture-owned-visit-impl`.
- Ownership: worker (Sonnet high, risk-area ladder) owns the new module, focused tests and [implementation note](FIXTURE_OWNED_VISIT.md); lead owns protocol/status docs/Git; independent critic (Opus medium) accepts.
- Course: the worker stopped on an unsatisfiable premise (a live head never carries a SUCCEEDED START after READY) and proposed the history-based check; the lead amended the protocol, then added the optional owner `control_lock` from e4c3c design.
- Status: complete after independent acceptance, source `132ed92` plus a doc-only formatting fix. 106 focused tests (three worker runs, five reviewer runs and one under 16 CPU burners), 1614 full-suite tests (453.23 s), locked sync, Ruff lint/format, standard and clean mypy (114 files), wheel/sdist, a source-external installed-wheel smoke with 47 exact runtime pins (real bind/visit/audit at revisions 1/2, STOP/STOPPING refusals, mark-then-close, RUNNING head without START), unchanged 203 exports/85 public schema exposures/prior source files and mutation probes passed. Review found only the note's example failing `ruff format --check` (Ruff formats Markdown code blocks); fixed and rechecked.


## 80. M1-05e4c3c installed fixture owner dispatch implementation

- Objective: integrate the accepted owned visit into the installed fixture owner, with one lane, bounded discovery, counted/uncounted retry ledger and complete STOP/signal/failure drain.
- Candidate: `d784118`, branch `feat/fixture-owner-dispatch`, worktree `../agent-harness-worktrees/fixture-owner-dispatch-impl`, baseline `58f9ba2`. The completed candidate was recovered from the prior quota pause without rewriting source/tests.
- Acceptance: all 14 [protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md) implementation criteria passed independent process/lifetime/authority review on 2026-10-29. Independent focused checks passed 187 tests; fresh frozen full checks passed 1656 tests (736.39 seconds), locked sync/Ruff, standard and clean mypy (116 files), wheel/sdist and source-external installed-child dispatch/audit/STOP/refused-restart smoke with all 47 applicable exact runtime pins. No baseline flake occurred. Existing package schemas/exports, dependencies and accepted owner/visit tests are unchanged.
- Boundaries: fixture-only single-generation dispatch; no retained-history restart or abandoned takeover, new operator command, general Task cancellation, live provider or product Role. M1 remains open.
- Status: complete after independent acceptance. e4c4 protocol/implementation, e4d whole-path acceptance, e5 transport, M1-05f cancellation and M1-06 UI remain required. The [UI review prototype](ui-review/README.md) was subsequently accepted by the user as the M1 visual/navigation basis on 2026-10-29; product UI behavior is not implemented.


## 81. M1-05e4c4 retained-history restart and abandoned-owner protocol

- Objective: permit fixture restart over directly verified closed originals and reconcile an absent previous owner without replaying any old invocation.
- Baseline/worktree: develop `18bc171`; branch `docs/fixture-history-restart`, worktree `../agent-harness-worktrees/fixture-history-restart`. Prerequisite e4c3c implementation is independently accepted.
- Design: [e4c4 protocol](FIXTURE_HISTORY_RESTART_PROTOCOL.md), new bounded history-assessment helper plus existing owner/control integration. Nonterminal, missing or ambiguous execution facts remain unresolved and block startup. No prior-generation visit, runner call or execution mutation is authorized by the history helper.
- Ownership: lead owns protocol/status/Git; independent critic checks actual APIs, direct closure evidence, abandoned recovery, deadlines/CAS, context/lease lifetime and scope.
- Status: complete after independent decision acceptance. Source/API evidence, ASCII/local-link/diff checks and unchanged source/tests/dependencies passed. Two implementation cautions are explicit: final multi-original rechecks use live rebound contexts, and a new unbound START must be distinguished from old active bindings. No restart behavior is implemented or behaviorally accepted by this document; implementation is next. Supported read-only quota at `2026-10-29T10:06:17Z` for `/home/sr/codex-home` reported 73 percent five-hour and 34 percent weekly remaining (300/10080-minute windows), without a model turn.


## 82. M1-05e4c4 fixture restart implementation

- Objective: implement the accepted [restart protocol](FIXTURE_HISTORY_RESTART_PROTOCOL.md), allowing a next fixture owner only over exact journal-verified closed originals and an absent predecessor, without replaying old work.
- Baseline/worktree: develop `8fc3ae3`; branch `feat/fixture-history-restart`, worktree `../agent-harness-worktrees/fixture-history-restart-impl`.
- Ownership: junior worker owns the new `runtime/fixture_restart.py`, scoped `runtime/fixture_owner.py` integration, focused restart tests, intentionally changed retained-history expectations and implementation note; lead owns Git/status documents. Independent critic accepts process/recovery/authority behavior.
- Acceptance: every protocol implementation-evidence item, including direct closure without caller observation, exact inventory/spec/history/receipt validation, no execution mutations, live context final rechecks, BUSY/refusal preservation, actual process absence/identity, abandoned recovery with old UNKNOWN command and next-generation claim, deadline/signal/CAS and installed restart/new-task behavior.
- Verification sequence: focused tests and locked tools first; independent source review, then frozen full suite/build/source-external exact-lock smoke and final independent acceptance. Reuse valid evidence and repeat only after a relevant change or unresolved risk.
- Status: implementation in progress; no new restart behavior is accepted yet. M1/e4d/e5/Task cancellation and UI acceptance remain open.


## 83. M0-07 visual direction and M1 UI foundation

- Decision: on 2026-10-29 the user explicitly accepted the [interactive prototype](ui-review/README.md), source `1eda7ca`, as the M1 style and navigation basis. This accepts soft raised/inset surfaces, sidebar/project navigation and both theme directions; it does not accept fixture interactions as implemented product behavior.
- Evidence: representative light overview, dark recovery detail and narrow detail screens; browser theme/system/persistence, Back/Forward, focus, narrow overflow, separate drafts, six truthful fixture states and zero external requests passed. Measured normal-text contrast minima were 4.59:1 light and 4.76:1 dark. No application suite was run for the standalone design artifact.
- Next: implement a representative package-owned local application shell using these tokens, actual health/capability information and honest unavailable/empty states. Backend submission/status/cancellation wiring and full M1-06 acceptance remain separately required.


## 84. M1-06a approved local application shell

- Objective: implement the user-approved visual/navigation basis as a package-owned local shell, with real health information, both themes and truthful unavailable data/actions. This is a representative frontend slice, not the integrated M1 task UI.
- Baseline/worktree: develop `d6c69be`; branch `feat/m1-ui-shell`, worktree `../agent-harness-worktrees/m1-ui-shell`.
- Ownership: junior worker owns new Control Plane web assets, scoped app/launcher text and root destination, focused UI/launcher tests and implementation note; lead owns Git/status docs. Runtime restart work owns disjoint files in its isolated worktree.
- Acceptance: source-independent installed assets, HTTP/content/traversal checks, unchanged health/loopback/startup boundaries, readable approved light/dark UI, keyboard/narrow navigation and Back/Forward, theme persistence/no flash, real status failure/unknown handling and no fixture data or fake backend success in product flows.
- Verification: focused checks/browser QA and locked tools, then independent review and frozen full/build/external-wheel evidence before acceptance. No new backend write or provider/owner capability.
- Status: complete after independent source review and final acceptance, source `476d77d`. The frozen-source full suite passed 1659 tests; focused UI/launcher tests, locked Ruff/mypy, wheel/sdist, a source-external installed-wheel HTTP smoke with served-byte hash checks, traversal refusal and Chromium checks (themes, persistence, Back/Forward, focus, narrow overflow, stale health, contrast minima 4.59:1 light and 4.76:1 dark) passed. Task/configuration transport integration, real project/effective-context/task-result/cancellation flows and complete M1-06 acceptance remain open.


## 85. M1 resumed integration work

- R/e4c4: finish existing `feat/fixture-restart-parking` at `ce434c9` against accepted R and prior rejection B1/N1/N2. Required evidence includes command-deadline-bounded repeated assessments, non-empty dead-owner recovery, every consistent interrupted crash shape parked without mutation/replay, conflict refusal and reliable durable-outcome tests. Initial focused/source review precedes one frozen final acceptance pipeline.
- F1: finish `feat/fixture-cancellation` at `d680db9`, immutable owned request storage and facade, fail-closed pre-intent skip, race-safe adapter-only user cancellation delivery, unchanged STOP and truthful post-receipt outcomes. New persistent/concurrency boundaries require independent review and actual process evidence.
- A: independently review existing `4db43ad` test-only authoring contracts and byte-compatible scenario omission; merge only with F2 consumption/enforcement.
- T: `cc6b0bc` is retained but not active until the A/F1/R interfaces are accepted; fix the recorded typing errors and wire cancellation only against those interfaces. U and full M1 acceptance follow, with no scope reduction.
- Status: active unaccepted work; fresh quota is recorded in the current handoff. No live provider, product Role, paid API, remote push or main promotion is part of this batch.


## 86. Resumed source-review checkpoints

- A: independent 135 focused authoring/submission checks found only two non-ASCII test literals. The `f064e75` test-only repair preserves the full module AST and runtime strings; independent delta review approved it. A is merged into the F1 topic for joint F2 development only, not into develop.
- F1: `d680db9` passed 275 worker focused checks and 162 independent focused checks; initial persistent-format/lifecycle source review approved. Final acceptance remains open pending integrated R/F2 regression, frozen full and installed-package evidence.
- F2: implementation proceeds in the cancellation topic after these source gates, consuming actual scenario and fixed policy from A. Required real receipt/closure/cancellation/unsafe-denial evidence remains as specified in the accepted design. A and F2 land together.
- R/e4c4: candidate passed 245 focused checks and locked tools. A real ten-original dead-RUNNING-owner regression exceeded the old two-second assessment budget and reached durable generation 2 without changing old facts. Independent classification/process/coverage review is in progress; this is not final acceptance.
- T: recorded mypy failures did not reproduce (129 files clean); 122 API/status/launcher focused checks passed. Independent security review then rejected GET-side catalog/Task provisioning and a cross-root configuration symlink read. Existing-only leased reads and pinned-resource validation are being repaired, including narrow compatible preparation/lock read APIs where necessary. Cancellation/dependency integration remains gated.
- Verification sequence: source/coverage gates per slice first, then frozen integration candidates with explicit separate criteria. A shared complete-suite result may support multiple criteria only when it tests their exact final combined source; it is never described as an unrun standalone check. Missing evidence still prevents acceptance.


## 87. R classification review corrections

- Initial independent R review rejected two real unsafe classifications: a missing Task store bypassed validation of retained/corrupt Run and invocation data, and an orphan report with fabricated observed values was accepted without result references. The original fixed-budget liveness issue is corrected, but R remains unaccepted until these defects and relevant positive/negative cases pass.
- The same junior worker owns the scoped helper/test corrections. The accepted design is clarified: BUSY is an audited non-fact claim only; missing Task permits only other provably empty valid stores; report derivation must match actual verified results. Read-only recomputation grants no mutation, closure, retry or execution authority.
- No new product decision or broader recovery scope is introduced. Interrupted consistent work remains parked; corruption or unsupported facts still refuse startup.

## 88. M1 core integration acceptance

- Scope: R (restart parking, including the zero-length trailing store window), F1, A and F2, merged on `feat/m1-core-integration` with integration seam tests. Record: [M1 core acceptance](M1_CORE_ACCEPTANCE.md).
- Evidence: independent R reviews of `914f3ba` and `4bc23fd`; independent integrated-core review of `0845d02`; frozen full suite, 1883 passed; wheel/sdist; source-external installed acceptance of whole path, crash recovery, cancellation and policy.
- Status: core accepted and merged into develop (`428e5f1`). T (API) and U (UI) are integrated on `feat/m1-integration`; see sections 89 and 90.

## 89. M1-06b UI integration implementation

- Objective: connect the approved shell to the source-reviewed T API: actual Project configuration/revisions, seven-layer saved-context preview, scoped Task submission/list/detail/result/evaluation/cancellation, Runtime lifecycle and honest unknown/busy/pending/unresolved states.
- Worktree: `../agent-harness-worktrees/m1-ui-integration`, branch `feat/m1-ui-integration`, based on develop plus reviewed T and A interfaces. Lead owns Git/status; junior owns package web assets and focused UI tests/note.
- Gate: backend writes/scenario execution in previews remain disabled until reviewed R/F1/A/F2 are integrated. UI development may use scratch route mocks for interaction checks, but no fake records or outcomes are embedded in product assets and mocks never count as milestone evidence. Final acceptance requires the actual installed API/owner path.
- Acceptance: exact actual API contracts/write header, scoped drafts and CAS conflict handling, stable submission identity across ambiguous HTTP retries, no synthetic terminal/cancellation/runtime outcome, verified results distinguished from caller claims, safe text rendering, both themes/focus/narrow navigation.
- Status: implementation in progress; T final dependency/cancellation wiring and R corrections remain open.
- Integration: `feat/m1-integration` merges the reviewed core, T `ee8d4c3` and this UI. T status derivation was checked against real R restarts (one status-layer fix for the zero-length store shape, plus API-level tests); the integrated candidate is not accepted.

## 90. M1 integration candidate and quota-pause handoff (2026-11-03)

Section 88 records the accepted core (`feat/m1-core-integration`, merged into develop as `428e5f1`). This branch, `feat/m1-integration`, is that core plus T and U. Recorded when the five-hour developer window reached 92 percent used (reset 2026-11-03T10:50:00Z). No new task is started until a fresh reading is below 90 percent.

- Source state: `d8f5261` (code), `83ae2d6` (docs). The frozen full suite on `d8f5261` passed 2077 tests; locked tools, mypy (142 files), `node --check`, wheel and sdist passed. M1 is NOT accepted.
- Independent reviews (all approved): UI fixes `9ceb4d3..7fa1591` (nine findings); T delta `b643ce3..ee8d4c3` plus the merges at `a9f86eb`; `a9f86eb..ce0f08c` was first rejected (B1: 503 after a committed cancel), then `ce0f08c..d8f5261` was approved, covering B1 for all write routes and the derived `owner_condition` LOST/recovery projection.
- Installed UI acceptance, first run (wheel `ce0f08c`, real browser, installed package, real fixture owner): 9 of 11 criteria passed. Criteria 6 and 7 (owner crash while idle and during HOLD) failed on DEFECT-1: the Runtime kept showing RUNNING and Start was disabled after an owner SIGKILL. The backend recovered via the API; the parked HOLD Task was shown UNRESOLVED and never re-executed. `d8f5261` fixes DEFECT-1.
- Installed UI acceptance re-run on the `d8f5261` wheel (sha256 `ab73d34142ddfea1ede3c5ec4a46dea768d990aef905197f73a8fb10813e933e`, rebuilt from `git archive d8f5261` with an identical hash): all 11 criteria PASS. Criteria 6 and 7 issued START from the UI (OWNER LOST shown in both themes, generation 2, parked HOLD Task UNRESOLVED and never re-executed). Evidence (screenshots, driver, per-criterion results.json, logs), the core installed harness and all review reports are copied to `/home/sr/Projects/Workspace/agent-harness-evidence/m1-2026-11-03/`, outside the repository. Minor, non-blocking observations: a re-opened Task detail may briefly paint its cached status (about 100 ms) before the fresh read lands, and an outage shows the raw browser text "Failed to fetch".
- Known limitations recorded: a queued-cancelled Task reads `QUEUED` with cancellation `REQUESTED` (unverified) while an owner is active, because the owner writes no durable skip fact (post-M1 improvement candidate); a Runtime START/STOP can answer 503 after registration; a RUNNING owner with an UNKNOWN process observation cannot be stopped from the UI; and the core limitations in [M1 core acceptance](M1_CORE_ACCEPTANCE.md).

Next actions, in order:

1. Revalidate the quota reading and worktree status. The acceptance re-run passed on `d8f5261`; source after it is documentation only.
2. If any criterion fails, fix it on `feat/m1-integration`, have it independently reviewed, and re-run the affected acceptance criteria.
3. Independent M1 milestone audit (critic) against [M1 remaining design acceptance](M1_REMAINING_DESIGN.md#acceptance), using the frozen suite, reviews and installed UI evidence. Present the light/dark screenshots to the user for UI review.
4. On acceptance: record M1 acceptance in README, MASTER_PLAN and AGENTS status, then merge into develop. Never promote to main without the user.

Update after the quota reset (2026-11-03): the first independent milestone audit (on `bccb254`) confirmed every behavioral criterion but rejected on one UI-quality blocker: a disabled primary button looked enabled in both themes. `f063f85` fixes the disabled states of every button variant (disabled surface, dashed border, not-allowed cursor, muted label; contrast at least 5.8:1) and replaces stale Runtime command notices. `132b421` adds verified `failure` and `actions` fields to the Task detail and a "Failure cause" card, so the UNSAFE_ACTION refusal is visible in the UI. The frozen full suite on `132b421` passed 2084 tests. A third installed UI acceptance on the `132b421` wheel (sha256 `f0b1a8164e428f22d91a0abd465c277bff5589e4b5acf52448d8b2b20dea6bc0`, origin rebuilt identically) passed all 11 criteria, plus disabled-style, failure-cause and stale-notice checks. The evidence is in `ui-acceptance-3/` under the same evidence directory. develop (the core acceptance record) is merged into this branch (`bfbd150`, docs only). The independent milestone audit re-check of `bccb254..132b421` with the new evidence returned ACCEPT on `bfbd150` (code `132b421`). The evidence wheel hash is pinned to build commit `132b421`, because the wheel embeds README and a docs-only commit changes its hash. Non-blocking follow-ups: refresh the opening bullets of this section, which still describe `d8f5261`; add a truncation flag and tests for the 256-byte `error_message` cut and escaping; and add path and secret redaction of provider text before any live provider. The user reviewed the integrated UI live and accepted it on 2026-11-03.

**M1 accepted on 2026-11-03.** Record: [M1 acceptance](M1_ACCEPTANCE.md). The branch is merged into develop. Remaining follow-ups (non-blocking): a durable owner skip fact so that queued-cancelled Tasks become final while an owner runs; a truncation flag and tests for `error_message`; redaction of provider text before any live provider; and a friendlier outage message. Next scope (M2: product Runtime, the first product Role developed with the user, a live provider and the release candidate) needs the user's decisions before work starts.

## 91. M2-01a Codex profile home and launch specification

- Outcome: pure, offline `agent_harness.providers.codex.profile_home` and `method_policy`: Harness-owned per-profile CODEX_HOME/HOME/TMPDIR/XDG layout (0700, symlink and traversal refusal), a config.toml regenerated atomically on every launch (hardened approval/sandbox/network/web-search/analytics settings, 20 default-on features disabled), an environment built from scratch, the exact `codex app-server --strict-config --listen stdio://` argv for an explicit binary, a pre-launch integrity check refusing foreign instruction/extension sources in the home, a pure config/read layer validator, and an outgoing JSON-RPC allowlist/denylist with parameter guards (per-method parameter key allowlist; thread/start must send allowProviderModelFallback=false explicitly). Design and evidence: [Codex profile home](CODEX_PROFILE_HOME.md), [Codex CLI inventory](research/CODEX_CLI_INVENTORY.md).
- Branch: `feat/codex-profile-home` (worktree `../agent-harness-worktrees/codex-profile-home`), based on develop `df2e01c`. A parallel worker owns the app-server client and JSON-RPC modules; this slice shares only the package `__init__.py`.
- Evidence: unit and filesystem tests; an opt-in live check against codex-cli 0.166.0 (initialize, initialized, config/read only; no prompt, thread, turn or login) confirmed `--strict-config` acceptance and the generated values with a single user layer. Not yet verified live: that AGENTS.md discovery is actually off, whether bundled system skills under CODEX_HOME can be disabled.
- Open: product code that launches the process, login/credential provisioning, quota observation, the adapter, and independent review of this slice.
- Acceptance: independent Opus review REJECTED twice (open param fields such as `config`, `$CODEX_HOME/.env` loading, unchecked turn/start input items), each fixed; accepted at `0fdacb6` and merged into develop as `b86b071`.

## 92. M2-01b Codex app-server JSON-RPC client

- Outcome: `agent_harness.providers.codex.jsonrpc` and `client`: an asyncio stdio client for `codex app-server` started from an explicit launch spec (no os.environ, no PATH lookup) in its own process group; policy-checked handshake and calls (exact checked bytes are written, one deadline per call), bounded framing, notification and stderr buffers that fail closed, server requests answered through a handler with a schema-validated decline table and never auto-accepted, and teardown that escalates stdin close, SIGTERM and SIGKILL to the process group and always reaps. See [Codex app-server client](CODEX_APP_SERVER_CLIENT.md).
- Evidence: 86 focused tests against a scriptable fake app-server (no real binary, no network), including an end-to-end test with the real method policy; full suite 2411 passed with one load-related failure in the unchanged `test_empty_owner.py`.
- Acceptance: independent Opus review REJECTED once (schema-invalid legacy decline payload, handler cancellation leaving a request unanswered), fixed in `06c348a` and approved.
- Limits: process-group containment is best effort (a descendant calling setsid escapes it); an owned boundary such as a cgroup remains a gate before live execution. The schema checks originally ran only when `AGENT_HARNESS_CODEX_SCHEMA_DIR` was set; since `f14f0ae` they run by default against the vendored 0.166.0 bundle.
- Follow-ups: vendor the needed response schemas so default runs check them; investigate the intermittent `test_empty_owner.py` failures under full-suite load.
- Next: M2-01c Codex adapter (thread/turn mapping to provider contracts, approvals routed to the Harness authorizer, interrupt/cancel, layer validation after initialize) and quota observation through `account/rateLimits/read`.

## 93. M2-01d Codex read-only quota observation

- Outcome: `agent_harness.providers.codex.quota.observe_codex_quota` runs a short-lived app-server per profile and sends only initialize, initialized, config/read (layers validated), account/read and account/rateLimits/read (supportsLunaReserve=false, excludeResetCreditDetails=true). It returns a `QuotaObservation` with READ_ONLY_SNAPSHOT evidence plus a PII-free snapshot of windows, buckets and plan. AVAILABLE only with `ordinaryUsageAllowed` true and no reached signal in any bucket; SUBSCRIPTION_INCLUDED only for allowlisted plan types with strictly typed, inactive credit and spend signals; anything malformed or unrecognized is UNKNOWN. Reset times are hints only. See [Codex quota observation](CODEX_QUOTA.md).
- Evidence: fake-server tests and an opt-in live check against an empty unauthenticated profile (AUTH_REQUIRED, UNKNOWN). The authenticated response shape has not been observed.
- Acceptance: independent Opus review REJECTED once (malformed credit data and unrecognized plan types classified as subscription), fixed in `0fad843` and approved.
- Open: a reached signal in a non-primary bucket only demotes to UNKNOWN; whether such buckets gate ordinary usage needs live evidence after the user logs in and authorizes the read.

## 94. M2-01c Codex app-server provider adapter

- Outcome: `agent_harness.providers.codex.adapter.CodexAppServerAdapter` implements `ProviderAdapter`: one app-server process and one thread/turn per Attempt; CLI version must be exactly 0.166.0; config layers validated with cwd = workspace; ChatGPT-plan account required before any thread (API key, Bedrock, GCP refused); the echoed thread settings must match (on-request, reviewer user, workspace-write without network, writable roots empty or the workspace); approvals routed to the Harness authorizer and answered "accept" only on an explicit allow for that exact item, with grantRoot file changes and non-command kinds declined unasked; timeout and cancellation interrupt the turn then tear down; outcomes and effects never claimed beyond observation. Additive contract field `ProviderExecutionResult.provider_session_ref` (Codex thread id, omitted from serialization when unset so existing digests are unchanged). See [Codex adapter](CODEX_ADAPTER.md).
- Evidence: fake-server tests; full suite 2529 passed (reviewer run). Nothing is verified against the real binary yet.
- Acceptance: independent Opus review REJECTED once (receipt digest change from the new field, session-wide grantRoot accept, stdin injection indistinguishable from commands), fixed in `73c4a38` and approved.
- Open: the task text currently goes to developerInstructions with a fixed turn prompt (request contract has no prompt field); live approval ActionRecords are not pre-planned intents and cannot yet be retained in `ProviderInvocationReceipt` (integration design decision for M2-03); callers must serialize executions per profile.

## 95. M2 handoff 2026-11-03 (quota pause)

- State: M2-01a/b/c/d (offline Codex foundation) are accepted and merged into develop. The Developer Role draft is on `docs/role-developer` (`eb6fcd0`) awaiting the user's approval. Development paused at 84 percent five-hour use.
- Waiting on the user: (1) log in Codex Work and Codex Home into Harness-owned profile homes (the lead provides exact `CODEX_HOME` paths); (2) authorize a bounded number of subscription model turns for live verification (proposed: up to 10 short threads per account, no credits, no reset-credit use); (3) approve or revise the Developer Role draft; first provider Codex CLI is a lead proposal open to override.
- Next without the user: integration design for M2-03 (adapter -> invocation journal including live approval actions, Task workspace per Task, per-profile serialization), M2-02 authorizer implementing the Developer Role permission rules, an owned process boundary (cgroup) for live execution, M2-07 resume design using `provider_session_ref`, M2-08 switching design on top of the quota observer; vendor the Codex response schemas so default test runs check them; investigate intermittent `test_empty_owner.py` failures under full-suite load.
- Live verification list once authorized: AGENTS.md discovery actually off, bundled `skills/.system` effect, real userAgent format, real item and turn shapes, approval round trip, auth and usage-limit error signals, authenticated rate-limit shape, thread/resume by id.

## 96. Live profile login and first authenticated quota reads (2026-11-04)

- The user logged Codex Work and Codex Home into Harness-owned homes under `~/.local/share/agent-harness/profiles/{codex-work,codex-home}` (layout of [Codex profile home](CODEX_PROFILE_HOME.md)), running `codex login -c 'cli_auth_credentials_store="file"'` under `env -i` with only PATH, HOME, TMPDIR, CODEX_HOME and LANG. This root is the working default until the profile registry (M2-10) owns it. The UI has no account screen yet; M2-10 was added because M2 had no item for it.
- Login side effects: CODEX_HOME holds `auth.json`, `auth.lock`, `log/codex-login.log` and `tmp/arg0-linux`; the integrity check accepts all of them. The browser opened by login ran with the profile HOME, so a Chrome profile (`home/.config/google-chrome`, `home/.cache/fontconfig`) now sits in the child HOME. The M2-10 login flow must run the browser step outside the child HOME, or use device auth.
- Read-only `account/rateLimits/read` through `observe_codex_quota` (no model turn), 2026-11-04 about 10:45 UTC: codex-work plan `team`, five-hour 0 percent, weekly 100 percent, `ordinaryUsageAllowed=false`, `credits.hasCredits=true` -> EXHAUSTED/METERED; codex-home plan `plus`, five-hour 0 percent, weekly 98 percent, `ordinaryUsageAllowed=true`, no credits -> AVAILABLE/SUBSCRIPTION_INCLUDED. Both weekly windows reset at about 11:46 UTC. One bucket (`codex`) per account.
- Live finding: at 100 percent weekly use `rateLimitReachedType` was null; `ordinaryUsageAllowed` and `used_percent` are the signals that matter. M2-08 must not depend on the reached type.
- User decision 2026-11-04 on purchased credits: every account profile gets its own "allow credit use" switch in the UI (part of M2-10, enforced by the M2-02 Spending Guard and the M2-08 switch logic). Off is the default: a profile whose account holds credits is used only while `ordinaryUsageAllowed` is true and every window is below a safety margin (lead default: no new turn at 90 percent or more), so plan quota is used and credits are not. On: credit use is allowed for that profile; per Agent-Harness.md section 10 it also needs an explicit limit the user sets, and unknown billing still fails closed. Turning the switch on is a recorded user action, never automatic. Until this is implemented, the observer's strict METERED result keeps Codex Work unused.
- Claude Work waits for the Claude adapter (M3); no isolated Claude login path is verified yet.

## 97. M2 integration design accepted (2026-11-04)

- Outcome: [M2 integration design](M2_INTEGRATION_DESIGN.md) revision 3, accepted after independent Opus decision review (revision 1 rejected for five blocking issues, revision 2 for three; all fixed). Decisions D1-D9 and the slice table there are the plan for M2-03, M2-07 and M2-08.
- Implementation notes from the final review, to carry into the briefs: M2-03c must name its mechanism against repository filter and diff drivers selected by a workspace `.gitattributes` (refuse such repositories or override each defined driver) and test it; M2-03a closes the interrupted Attempt in the same bundle write that copies journal rows, inside the validated chronology; M2-03b derives the lock-holder view from unit names or `/proc/locks`.
- Next: M2-03b and M2-03c in parallel; M2-03a journal and store work in parallel, adapter wiring after M2-03b.

## 98. M2-03 progress and live verification authorization (2026-11-04)

- Accepted and merged: M2-03a part 1 live action journal (`fe21bd9`, Opus APPROVE; non-blocking notes for M2-03d: journal-failure decline leaves no exchange-level marker, a timeout during the decision write can commit ALLOW while the fallback decline is sent (UNKNOWN), the PROVIDER_INVOCATIONS "consumers fail closed" sentence overstates Task closure, which is safe only through store re-verification, and the projection CONFLICT check for bundle actions without journal rows); M2-03c Task workspaces (`2e1e898`, Opus APPROVE plus two fixes: create rollback, remove refuses nested repositories); vendored Codex schemas (`f14f0ae`); test_empty_owner race fixes (`405e55c`). M2-03b was rejected once (cgroup emptiness read from `cgroup.procs` misses child cgroups) and is being fixed.
- Quota: after the weekly reset (read-only observation 2026-11-04 about 11:48 UTC) both accounts report 0 percent five-hour and weekly use; codex-work stays METERED (credits present).
- User authorization 2026-11-04: live verification model turns on Codex Home only, up to 10 short threads in a disposable test repository, no credits, no reset-credit use. Codex Work is excluded.
- Live verification done (`d248afa`, [report](research/CODEX_LIVE_VERIFICATION.md)): 10 of 10 threads, five-hour use 0 -> 3 percent, all teardowns `group_gone`. VERIFIED: native AGENTS.md discovery off, config layers, userAgent parsing, notification and item shapes, approval deny and allow round trip with journal and receipt, `thread/resume` by id in a new process, sandbox connect to the user bus refused (EPERM; busctl, abstract sockets and approved commands untested). Findings: F1 `/tmp` and `$TMPDIR` writable without approval; F2 bundled `.system` skills reach the model context (isolation gap); F3 `turn/completed.items` carries only the agent message, so command effects are known only from streamed item notifications (M2-03d must track effects from the stream, not from turn completion); F4 `thread/resume` returns full history, `excludeTurns` recommended; F5 `account/rateLimits/updated` has no `ordinaryUsageAllowed`, so the D8 in-turn guard must act on `usedPercent` from the notification and confirm with an in-turn `account/rateLimits/read`. Usage-limit and auth error signals remain untested. F1, F2 and F4 are assigned to M2-01e (in progress).
- M2-01e merged (`e38b636`): generated config adds `sandbox_workspace_write.exclude_slash_tmp` and `exclude_tmpdir_env_var` (strict-config accepted, echoed by config/read; the /tmp write was not re-run live) and `[skills.bundled] enabled = false` (offline evidence: `skills/list` empty and no skills block in `codex debug prompt-input`; lead reproduced the prompt check); `thread/resume` allows boolean `excludeTurns`. This closes the earlier "bundled skills/.system effect" item of the section 95 list. Open for the M2-03a adapter wiring: the effective-settings check should also require the two exclude flags.

## 99. Handoff 2026-11-04 (quota pause at 87 percent)

- Accepted and merged today: M2-03a part 1 live action journal, M2-03b profile lock and systemd scope launcher (`a134c5a`, rejected once for a `cgroup.procs`-only emptiness check, fixed), M2-03c Task workspaces, M2-01e config hardening, vendored schemas, live verification on Codex Home, test_empty_owner fixes. [M2 runner design](M2_RUNNER_DESIGN.md) accepted (revision 3 after two rejections).
- In flight: M2-03a part 2 (adapter wired to the profile lock and scope, boundary errors mapped, exclude flags in the settings echo), worker on `feat/codex-adapter-scope` in `../agent-harness-worktrees/codex-adapter-scope`, brief `/tmp/agent-harness-ecd7ac2e/brief-m2-03a2.md` (temporary). Implemented as `0196dca` (worker: full suite 2798 passed, 12 skipped; adapter requires scope settings; boundary, busy and leftover failures are typed non-provider exceptions `CodexNonProviderError`, which the runner must treat as "profile not eligible"; scoped quota entry point `observe_codex_quota_scoped`). Not reviewed: the Opus review was not started because five-hour use reached 92 percent. First step after the reset: Opus review of `a134c5a...0196dca`, then merge and fix the stale "not wired" sentence in docs/CODEX_SCOPE_LAUNCH.md.
- Briefs for M2-03d1 and M2-03d2 are written (`/tmp/agent-harness-ecd7ac2e/brief-m2-03d1.md`, `brief-m2-03d2.md`, temporary; their content follows the runner design and this section) and were held back at 88 percent so in-flight work could finish inside the window.
- Next after the quota reset: review and merge M2-03a part 2; then M2-03d1 (product catalog and snapshot builder) and M2-03d2 (runner kind, product projection, user-review evaluation, product closure) in parallel, with the final runner-review notes in their briefs (provenance as a catalog record keyed by project and snapshot id, not a snapshot field; dispatch-forbidden fact in d2's digest test; start-from-branch is a later M2-03c extension); then M2-03d3 runner with the fake adapter.
- Waiting on the user: approval of the Developer Role draft (`docs/roles/developer.md` on `docs/role-developer`), required before any real Task; the credit switch stays strict (Codex Work unused) until M2-08b and its live check.
- A first post-merge run of the Codex scope/quota/client/adapter tests had one transient failure and one error under load that did not reproduce; watch for it.

## 100. M2-03a part 2 accepted (2026-11-04)

- Merged `3cf53b7` after independent Opus APPROVE (focused 358 passed with real scopes; the reviewer regenerated the full 0.166.0 schema and confirmed `ThreadStartResponse.sandbox` is required and both exclude flags default false, so the strict echo check is right).
- For the M2-03d3 runner brief: `execute()` raises `CodexNonProviderError` (busy, boundary, leftover) after the invocation was marked DISPATCHED; the runner must record a definite not-started outcome (FAILED, effects NONE, process_terminated only if contained, the non-provider code) that does not count as a model turn, which needs an additive error kind or a store path closing the invocation as not started. A lock-path OSError during acquisition still maps to PROVIDER_FAILURE; the real thread/start echo of the exclude flags is not live-verified (a mismatch fails closed).
- In flight: M2-03d1 (product catalog) and M2-03d2 (runner kind, product projection and closure).

## 101. M2-03d1 and M2-03d2 accepted (2026-11-04)

- M2-03d1 product catalog and snapshot builder merged `dea9e7d` (Opus APPROVE; provenance claims now verified against immutable catalog rows and stored approval events after the review's forged-claim probe). Follow-up: `ProjectRepositorySettings` lives in `core/workspaces.py` and is imported by the state layer (no cycle); move it to contracts with a later contract change.
- M2-03d2 runner kind, product projection, user-review evaluation, `ProductChangeReport` and product closure merged `883d122` (Opus REJECT once: a stored review plus a FAILED or CANCELLED Run left no legal terminal write; lead decision: a review is accepted only on completed work and then only a COMPLETED Run end is allowed; reject closes FAILED through the evaluation-FAILED rule; the live branch head is checked only by `record_user_review` at decision time and closure uses stored facts). Ten FIXTURE digest pins reproduced on the pre-change code.
- In flight: M2-03d3a product runner core with the fake adapter (`feat/product-runner`), brief `/tmp/agent-harness-ecd7ac2e/brief-m2-03d3a.md` (temporary) carrying the d2 review carry-overs. Next: d3b restart recovery, quota-wait timer and Codex eligibility wiring; then M2-03d4 first real Task, gated on the approved Developer Role.

## 102. M2-03d3a accepted; d3b in flight (2026-11-04)

- M2-03d3a product runner core merged `124daf1` (Opus REJECT once: the provider-failure retry skipped the live-restriction re-read; fixed and the retry path tested with a disabled profile and a revoked Role). Adapter-reported NOT_STARTED is normalized to PROVIDER_FAILURE before recording, so only the runner writes NOT_STARTED. No LangGraph in the single-Step runner (design R5 amended `fd128a7`; LangGraph arrives with M2-09 with its own reconciliation contract).
- In flight: M2-03d3b restart recovery and quota wait (`feat/product-runner-recovery`, brief `/tmp/agent-harness-ecd7ac2e/brief-m2-03d3b.md`, temporary). Next: d3c Codex wiring (adapter factory with scope settings and Task resolver, scoped quota port, `CodexNonProviderError` as non-provider, eligibility table for codex 0.166.0 with its open live items, end-to-end test with the fake app-server); then M2-03d4 first real Task after the user approves the Developer Role.
- Handoff (quota pause at 97 percent five-hour use): M2-03d3b is implemented as `aebac27` on `feat/product-runner-recovery` (worker: full suite 3119 passed, 12 skipped; 43 recovery tests with crash matrices) and NOT reviewed. First step after the reset: Opus review of `fd128a7...aebac27`. Points for the reviewer and lead decision: (1) a PLANNED, never-dispatched invocation is retired by marking it dispatched and recording a runner not-started response `NEVER_DISPATCHED`, because the stores have no other path - check that this does not misstate the journal or count as a turn; (2) an empty SWITCH Step is retired by a runner bundle edit in the same write that opens the replacement; (3) two d3a defects fixed (decisions after a reconciled Attempt, re-publication stamps); (4) automatic RUNNER reconciliation also covers unsettled receipts, so a SUCCEEDED result with unproven containment becomes FAILED with effects UNKNOWN; (5) quota-wait records are files under `<state_root>/runner-quota-waits/`. Then d3c Codex wiring.


## 103. M2 recovery review and Codex composition resumed (2026-11-04)

- Supported read-only developer-profile quota observation at `2026-11-04T14:13:21Z`,
  `/home/sr/codex-home`, `account/rateLimits/read`: 97 percent five-hour and 99 percent weekly
  remaining (300/10080-minute windows), no thread or model turn.
- Independent d3b review of `fd128a7...aebac27` rejected two evidenced issues: an unsettled
  RECEIVED invocation checkpoints/projects before boundary proof, and failed observations can
  repeat for Agents sharing one profile. The recovery suite independently passed 63 cases;
  scratch probes reproduced both defects. A lead cancellation probe also reproduced runner-lock
  release while a checkpoint thread was still writing; started offloads must drain across repeated
  caller cancellation. A junior repair owns the runner/selector/tests and implementation note in
  `feat/product-runner-recovery`. Repair `8264553` passed independent delta review: 4 original
  probes and 6 repair regressions; the worker's combined runner/recovery suite passed 123 tests.
  The shared final offline verification below completes this library slice.
- Lead decision: synthetic DISPATCHED retirement is accepted only as an ordering marker,
  never proof a provider ran. The runner-sealed NEVER_DISPATCHED receipt records no start,
  effects NONE and no model turn; the marker/receipt crash gap remains conservatively unknown.
  A configured boundary must also gate public manual reconciliation before checkpointing.
- In parallel, the disjoint d3c topic `feat/codex-runner-wiring` composes the existing scoped
  Codex adapter, scoped quota observer, lock-first leftover cleanup and exact-version eligibility
  evidence behind the runner ports. Its tests use fake app-servers and disposable local scopes.
  Source `0dcd9ff`, including repaired d3b, passed independent composition review: 14 new tests
  (real adapter with fake app-server and actual scopes) and 13 selected existing failure cases.
  The worker also passed affected client/adapter/quota/scope suites and locked tools. No real
  provider or model execution is implied. Shared final offline verification is recorded below.
- No new live model turn is authorized here: the previous 10-thread verification budget is
  exhausted. The user approved [Developer definition v1](roles/developer.md), source `1aee842`,
  during this continuation; approval is recorded as `93c7cbd` on `docs/role-developer`. It pins
  runner-owned commits, exact Role instructions, explicit tools/skills and no calibration Tasks.
  Its passive source definition `ee2f249` passed separate independent review and a catalog
  compatibility check (1 passed), preserving the nine approved instructions and leaving it
  unapproved in disposable catalog tests. Authorizer enforcement, real catalog registration and
  activation remain separate gates. Runtime owner/UI integration and full M2 acceptance remain open.


- Final combined acceptance: frozen source `f7bf71d` passed `uv run --locked pytest -q`:
  3140 passed, 12 skipped in 1007.97 seconds. Live-test opt-in variables were unset. Locked sync,
  Ruff lint/format, strict mypy (201 files), wheel/sdist build, ASCII/local-link/diff checks and
  a source-external installed-wheel smoke with all 47 applicable runtime dependency pins passed.
  The smoke covers interrupted-Task reconciliation without redispatch, quota wait/due/resume,
  the actual scoped Codex adapter plus fake app-server through artifact/review/COMPLETED closure,
  and passive Developer catalog refusal without a stored approval. Later documentation-only
  commits preserve exact source, tests, lock and toolchain equality with `f7bf71d`.
- M2-03d3b, M2-03d3c and the passive Developer v1 source definition are accepted. Their source
  reviews remain separate; the full/build/installed evidence is shared for the exact combined
  code, not claimed as three separate full runs. Actual enforcement/activation and live M2
  acceptance remain open. Latest supported developer quota read at `2026-11-04T14:52:35Z`
  reported 44 percent five-hour and 91 percent weekly remaining, without a model turn; it is an
  observation with a timestamp, not proof of later availability.


## 104. Remaining M2 gates after offline Developer controls

- The approved Developer v1 now has an independently reviewed offline command/file enforcement
  path. This covers fixed Harness tools, exact Role/policy binding, live restriction checks,
  durable local authorization receipts, replay refusal and UNKNOWN effect handling. See section
  106 and the [design](DEVELOPER_TOOLS_DESIGN.md). This acceptance supersedes the next-step
  boundary implementation described in section 105.
- Full M2-02 remains open for the in-turn Spending Guard and verified account billing. The
  `billing.metered_controls` capability remains UNKNOWN; METERED and UNKNOWN profiles stay
  ineligible. No new live-turn authorization follows from offline enforcement acceptance.
- Developer v1 is not active in a product catalog. The explicit catalog write was rejected by the
  approval reviewer as a persistent permission-boundary change; no Role/catalog state was
  written. The accepted Role definition remains separate from catalog activation.
- Before a real Task, complete live billing and process-boundary verification under fresh,
  separately scoped user authorization. The previously bounded 10-thread allowance is exhausted.
- Runtime owner scheduling and operator visibility remain open. The accepted
  [TaskStore v2 migration and pagination slice](TASK_STORE_PAGINATION_PROTOCOL.md) is recorded in
  section 107. The bounded quota-wait index-reconciliation protocol in section 108 is accepted;
  implementation follows. Do not duplicate
  ProductRunner recovery logic.
- M2-07/08 offline resume and switching code remains separate from accepted normal owner
  integration and live evidence. M2-09 still needs an individually agreed Reviewer/Tester Role and
  fixed workflow. M2-10 account login/quota/removal UI, M2-05 release workflows and M2-06 user
  review remain open. M1 remains fixture-only. M2 exit precedes M3. No main promotion or remote
  write.

## 105. Developer execution admission boundary (2026-11-05)

- Supported read-only `account/rateLimits/read` for `/home/sr/codex-work` at
  `2026-11-05T14:20:14Z` reported 95 percent five-hour and 58 percent weekly remaining,
  with 300/10080-minute windows. No thread or model turn was started. This is a timestamped
  development observation, not a continuing availability claim or a product profile reading.
- A read-only source audit confirmed that Codex `on-request` approvals do not mediate ordinary
  in-sandbox commands, file reads or edits. The outgoing RPC allowlist controls Harness messages,
  not every operation performed by native provider tools. A workspace-write sandbox and an
  injected ActionAuthorizer therefore cannot establish all Developer permission boundaries.
- [M2-02a](DEVELOPER_EXECUTION_GATE.md) adds an explicit refusal for the reserved
  `role.developer` identity, all revisions, in the Codex composition factory and independently
  in direct adapter execution. It fails before execution setup; the composed runner creates no
  Step, Attempt, invocation or provider thread. Separate quota observations during Agent
  selection remain possible. Stored approval, altered instructions and an ALLOW authorizer do
  not bypass the gate. Unrelated offline fixture Roles retain their existing behavior.
- This bounded admission protection does not complete M2-02 or activate Developer. Next,
  establish and independently review the technical boundary that mediates commands, file access
  and privilege changes before implementing approval rules on top of it. Unsupported operations
  must remain refused. Semantic judgments about Task scope or test quality still require review;
  do not claim a prompt, command-name denylist or callback alone enforces them.
- The approved definition remains unchanged. No new product Role, real Task, live model turn,
  account mutation, paid use, main promotion or remote write is authorized by this slice.
- Independent review approved frozen implementation `79185f3`. Its 174 affected tests passed;
  the reviewer separately ran 11 selected refusal and existing fake whole-path cases without
  skips. Locked sync, Ruff lint/format, strict mypy, wheel/sdist, structural checks and a
  source-external installed-wheel factory/direct refusal smoke with 47 exact runtime pins
  passed. No full-suite rerun is claimed. Later documentation edits preserve the exact reviewed
  source, tests, lock and toolchain. M2-02a admission protection is accepted; full M2-02 permission
  enforcement and activation remain open.

## 106. M2-02 offline Developer command/file controls accepted (2026-11-06)

- The user-approved Developer v1 has an independently reviewed offline mediated file/command
  boundary on `feat/developer-tool-control`, source commit `11d3c08`, based on develop `df93d88`.
  The acceptance batch adds test typing fixes and a thread-safe STOP-during-snapshot regression.
- The final independent review approved the combined boundary. It rechecked all four prior
  rejection paths: visible filesystem mutation with failed directory fsync remains UNKNOWN;
  duplicate dynamic callbacks are idempotent and changed arguments are refused; revocation/STOP
  during snapshot preparation prevents dispatch and cleans up; cancellation after callback dispatch
  drains and prevents a false success. The code guard for cancellation during local authorization
  was reviewed as fail-closed; a direct timing test remains non-blocking hardening.
- Locked sync, Ruff lint/format and strict mypy passed (`219 source files`). Seven focused boundary
  files passed 87 tests on source and 87 against the separately installed wheel. The full offline
  suite passed 3261 tests with 13 skips in 900.41 seconds. Wheel and sdist built successfully with
  cached hatchling 1.27.0; installed-wheel tests used a fresh Python 3.13.12 environment and
  imported the package from `site-packages` outside the checkout.
- The sandbox's pytest selector required a temporary polling-loop test plugin. The final full run
  used the branch venv directly, a clean environment with `uv` available, no child wrapper, and
  real local bubblewrap/loopback fixtures. An earlier contaminated run had four environment-only
  failures; each was reproduced passing with the corrected environment before the final full run.
- This accepts only offline M2-02 command/file enforcement. Account billing remains UNKNOWN and the
  in-turn Spending Guard/live billing evidence are open. No real provider turn, model task, paid
  use or account mutation occurred.
- The product catalog was absent at last inspection. The explicit Developer activation command was
  rejected by automatic approval review as a persistent permission-boundary change; it wrote no
  catalog file. Do not retry through another path. Catalog activation remains pending through the
  supported user-facing approval flow; the Role is not active.
- Runtime owner scheduling, Task enumeration, integrated M2-07/08 evidence, Reviewer/Tester
  collaboration and workflow, M2-10 UI, M2-05 release workflows, M2-06 user review and the full M2
  exit remain open. M3 stays gated on M2 exit. No main promotion or remote write.

## 107. M2 TaskStore v2 migration and pagination accepted (2026-11-06)

- Source commit `4fcab8f` on `feat/m2-taskstore-v2` adds strict v2 format validation, direct v2
  initialization, an explicit canonical-path v1 migrator, immutable created-time keying and
  bounded Project-scoped Task pages. Migration validates every scoped chain under `BEGIN
  IMMEDIATE`, preserves request/receipt JSON bytes, and rolls back the complete v1 database on
  failure. Ordinary construction never migrates v1 implicitly.
- Page reads use `(created_at_us, task_id)` keyset ordering through the composite index. Each page
  validates every returned Task's complete receipt chain and recomputed index key in one read
  transaction. The cursor is traversal state only; full recovery passes restart at the beginning.
- Independent review accepted the implementation. Locked sync, Ruff lint/format, strict mypy
  (`219 source files`), 188 affected tests, the full offline suite (`3279 passed, 13 skipped`),
  wheel/sdist build, and source-external installed-wheel pagination smoke passed. Both first-page
  and keyset query plans use the composite index without a temporary sort.
- No Task database was operationally migrated. The migration was exercised only against temporary
  test databases. No Runtime owner, scheduler, live provider, account mutation, or paid operation
  is included.
- The quota-wait reconciliation protocol in section 108 is independently accepted and implemented
  in section 109. The bounded Product owner/scheduler protocol in section 110 is independently
  accepted.
- Next: implement the offline Runtime owner/scheduler against the accepted TaskStore and quota-wait
  APIs. M2 remains open for in-turn Spending Guard and billing evidence,
  owner/operator integration, M2-07/08 integration, the agreed Reviewer/Tester Role/workflow,
  account UI, release workflows and user review. M3 remains gated on M2 exit. No main promotion
  or remote write.

## 108. M2 quota-wait index reconciliation protocol accepted (2026-11-06)

- User decision (2026-11-06): the target workflow is a persistent chat-submitted Task that runs
  independently of the chat window, switches automatically among eligible accounts, waits
  automatically when all are quota-blocked, and resumes after fresh quota checks without manual
  intervention. Ask the user only for genuinely unresolved questions that code and documentation
  cannot answer. Safety, authorization, and verified recovery gates still apply.
- The accepted [quota-wait reconciliation contract](QUOTA_WAIT_RECONCILIATION_PROTOCOL.md) uses
  one bounded TaskStore page as the discovery authority and the quota-wait file only as a timing
  hint. Missing or unreadable wait metadata is due immediately; a due-page read performs no writes
  or provider activity. A later runner visit must re-read Task state and timing under the
  Task lock before advancing.
- Research traced the original gap: `due_quota_waits` enumerated index files, so a waiting Task
  without one was invisible. TaskStore pages are Project-scoped and internally consistent, but a
  multi-page pass is not a snapshot and must restart at the beginning after process restart.
  Task IDs can repeat across Projects while `state_root` is not proven Project-exclusive.
- Status: the design was independently accepted and implemented in section 109. It includes
  bounded Project Task pages, reserved Project-qualified wait records with identity-checked
  legacy fallback, composite due-visit locks, and locked state/timing revalidation. The review
  fixed and tested two edge cases: UTC underflow in malformed wait timestamps and collision between
  valid Project IDs and legacy flat filenames. No Runtime owner, scheduler or live provider
  integration is included in this slice.

## 109. M2 quota-wait reconciliation implementation accepted (2026-11-06)

- Source commits `b2503fd` and review fix `59cac37` on `feat/quota-wait-reconcile` add one-page
  TaskStore-based due discovery, exact continuation cursors, `visit_due_quota_wait` revalidation,
  Project-qualified wait paths under a reserved namespace, identity-checked read-only legacy
  fallback, and composite Project/Task locks. Explicit `run()` remains an unrestricted resume call.
- Independent implementation review accepted the code after reproducing and fixing timestamp
  normalization overflow and a Project-ID/legacy-file collision. Focused runner/recovery checks
  passed (`131 passed` after the fixes), and the first implementation passed the full offline suite
  (`3285 passed, 13 skipped`), locked Ruff/format/mypy, build-independent structural/ASCII checks.
  The narrow review-fix delta passed its regressions, focused runner/recovery tests, and locked
  Ruff/format/mypy; no second full-suite run was needed for that delta.
- This provides discovery and revalidation only. Provider observer failures still require explicit
  handling evidence; no owner timer, scheduler, chat-disconnect execution, STOP lifecycle,
  dispatch, live provider, account mutation, or paid operation is accepted.

## 110. M2 Product Runtime owner and scheduler protocol accepted (2026-11-06)

- The user-directed target is durable chat-submitted work that continues independently of the
  chat connection, switches among eligible accounts, waits when all are quota-blocked, and resumes
  automatically after fresh quota checks.
- The accepted [Product Runtime owner protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md) defines a
  single lock-owning offline coordinator over already-persisted PRODUCT Tasks. It consumes bounded
  Project Task pages, alternates Projects/pages fairly, uses only ProductRunner `run` and locked
  due-wait visits, restarts scans from the first page, and fences STOP before draining active work.
  Existing `EMPTY_OWNER_ONLY` control files and behavior remain immutable; product dispatch needs
  its own reviewed control capability and durable generation/command fencing.
- Status: design independently accepted. No Runtime owner or scheduler is implemented. The
  in-turn Spending Guard, verified billing, observer-error classification, integrated
  resume/switch evidence, individually developed Reviewer/Tester Role, account UI, release
  workflows and M2 user review remain open. M3 remains gated on M2 exit.

## 111. M2 ProductRunner owner seams implemented (2026-11-06)

- This offline implementation adds `ProductRunner.recover(key)`, which resolves existing
  interrupted facts and returns READY or RECOVERING without starting another Attempt or calling an
  adapter. It also adds a generation-scoped split-phase dispatch port: the adapter wraps the actual
  request send/ack, durable invocation dispatch marking and STOP commit share one fence, and bounded
  timeout cancellation/drain either completes or blocks subsequent dispatch and STOP acknowledgment.
- Codex wraps the actual `turn/start` JSON-RPC call and acknowledgment; Fake wraps its exchange
  boundary. An ambiguous handoff is parked in RECOVERING immediately, with no next Attempt in that
  runner call. Recovery retirement of a never-dispatched invocation stays on its separate synthetic
  NOT_STARTED path.
- Focused implementation checks passed: 297 runner/recovery/dispatch and Codex composition/adapter
  tests, followed after the final adapter-boundary regression by 83 dispatch/recovery and exact
  Codex send/ack tests. Locked sync, Ruff lint/format, `mypy src tests` (222 source files),
  `git diff --check`, and ASCII checks passed. No full suite or build was run for this seam.
- Independent implementation review accepted the seams after reproducing and fixing two STOP
  races: repeated cancellation during drain can no longer release a live send; cancellation after
  Codex `turn/start` begins records ambiguity rather than CANCELLED/NONE. A recovery-only crash
  matrix established READY for absent invocation (the provider handoff is provably not started),
  PLANNED retirement, and RECOVERING for unresolved DISPATCHED work. The four affected focused
  files passed 240 tests; the narrow recovery follow-up passed two source tests plus eight
  independently selected tests. Locked Ruff/format/mypy and structural checks passed. No full suite
  or build was run for this slice.
- This accepts runner seams only: no owner, Product Runtime control mode, scheduler,
  live-provider enablement or M2 acceptance is included. The accepted [owner protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md)
  remains a design pending implementation.
## 112. M2 Product Runtime control mode protocol accepted (2026-11-06)

- The accepted Product owner design requires a dispatch-capable control identity while preserving
  existing immutable `EMPTY_OWNER_ONLY` and `FIXTURE_DISPATCH` meanings.
- The accepted [Product Runtime control mode protocol](PRODUCT_RUNTIME_CONTROL_PROTOCOL.md)
  extends the accepted control journal with an immutable `PRODUCT_DISPATCH` mode value only; it
  leaves the SQLite schema and generic command/owner records unchanged. It requires exact-mode
  reopen refusal and binds the Product owner generation, `BEGIN_STOP`, and adapter handoff fence
  through the existing accepted Runtime control semantics.
- Status: accepted design. The mode-only store extension is recorded in section 113. No Product
  controller, owner process, scheduler, live provider, or account action is included. Product
  owner implementation still requires the separate controller, process, and STOP/handoff
  integration against the accepted owner protocol.

## 113. M2 Product Runtime control mode extension accepted (2026-11-06)

- `SQLiteRuntimeControlStore` accepts the exact additional mode `PRODUCT_DISPATCH`. The default
  remains `EMPTY_OWNER_ONLY`; `FIXTURE_DISPATCH` keeps its existing behavior. Reopen checks match
  the selected runtime and mode exactly. Schema version 1, application ID `1096111179`, format
  identity, metadata keys, command contracts and transition behavior are unchanged.
- Focused tests cover all three modes, all six cross-mode reopen refusals with byte-identical
  database contents and retained receipts, strict invalid-mode rejection before path I/O or clock
  reads, cached read/write refusal after mode drift, concurrent initialization with competing
  modes, and rejection by an older-mode simulation. The existing history behavior is exercised in
  all three modes.
- Locked `uv sync --locked` passed. The focused runtime-control/history, fixture-resource/owner,
  local-control-service and EMPTY_OWNER_ONLY owner suites passed 214 tests. Ruff lint/format and
  strict `mypy src tests` (222 source files) passed; wheel and sdist built. A source-external
  installed-wheel smoke used all 47 locked runtime pins and verified initialization/reopen in each
  mode plus byte-preserving cross-mode refusals. `git diff --check` and ASCII checks passed. The
  full suite was not run.
- This is only a store mode extension; no Product controller, owner, scheduler, provider dispatch,
  live permission, account action, or full M2 acceptance is included. Independent implementation
  review approved the implementation and narrow follow-up.
- The first implementation review rejected only the inherited e4a invalid-mode error assertion
  and its historical protocol wording after the fixed message expanded to list all three modes.
  This narrow follow-up updates that assertion and explicitly preserves e4a's historical scope;
  `tests/unit/test_sqlite_runtime_modes.py` passed 52 tests and the runtime-control/history suites
  passed 78 tests. Ruff lint/format, diff and local-link/ASCII checks passed. No full suite was run
  for the narrow follow-up.

## 114. M2 Product Runtime bounded scheduler accepted (2026-11-06)

- Source commit `c7cd179` on `feat/product-runtime-scheduler` adds an offline in-memory scheduler
  over explicit Project/Role bindings. It validates runner identity against each binding, uses
  bounded Project Task pages and ProductRunner due-wait discovery, retains per-lane page buffers
  and cursors only in memory, and starts each new scheduler at the first page. Each turn checks an
  owner-state gate, recovers the Task before forward progress, and visits at most one Task; due
  visits now receive the same cancellation event as normal runs.
- The independent review approved after 20 focused scheduler/recovery tests passed, plus separate
  cancellation-drain and visit-serialization probes. The implementation passed 15 scheduler tests,
  three ProductRunner recovery tests, Ruff, format, strict mypy on the touched files, diff and
  ASCII checks. The full suite was not run for this slice.
- This is a scheduler library component only. Product process ownership/controller, durable
  START/STOP transitions, shared dispatch-handoff composition, restart process-boundary evidence,
  persisted Product binding configuration, live-provider acceptance and full M2 acceptance remain
  open. No live provider, Task submission, account mutation or paid operation was performed.

## 115. M2 Product Runtime resource and binding protocol accepted (2026-11-06)

- The accepted in-memory scheduler needed a resource factory and durable Project/Role bindings so
  a detached owner can reconstruct its stores after the originating request ends. The accepted
  resource protocol and its offline factory are now implemented and independently accepted; the
  remaining process owner and command lifecycle are tracked below.
- The accepted [Product Runtime resource and binding protocol](PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md)
  defines a strict bounded manifest, fixed resource layout and fake-only version 1. It requires
  exact Product control mode, a dedicated state root, supported pre-existing stores, explicit
  Project-scoped workspaces and branches, invocation format v2, exact Project/Role identity
  checks, and manifest revalidation inside the shared handoff gate before every provider send. It
  does not configure or enable a live provider.
- Commits `d74c4ca` and `44e726e` on `feat/product-runtime-resources` implement the strict bounded
  manifest loader, no-follow reads, pinned digest/file identity and revalidation, fixed path
  derivation without store creation, and opt-in Project workspace paths and hashed branches.
  Workspace record reopening accepts the same branch policy as creation; callers without the
  Product namespace keep their existing layout and branch names.
- Commits `f5cc378` and `6f7b81b` on `feat/product-runtime-resource-factory` add an existing-only
  factory that preflights all seven fixed SQLite stores, exact formats and identities, Product
  control mode and Runtime identity, TaskStore v2 and invocation v2 before opening any store. It
  constructs approved Project/Role bindings with isolated workspaces and fake-only adapter/quota
  ports. Unsafe runner, quota-wait and workspace directories are rejected and pinned for handle
  revalidation; no store or Task migration is performed.
- Independent review found and fixed two boundary defects before acceptance: Product workspace
  records initially failed to reopen under their hashed branch namespace, and symlinked runner
  directories could write quota-wait state outside the root. The final focused resource/workspace
  run passed 106 tests, with Ruff, format, strict mypy, diff and ASCII checks. No full suite was
  run. No process owner/controller, START/READY/STOPPED lifecycle, command monitor or live provider
  is implemented.
- The shared child-side generation handoff and STOP fence are independently accepted in section
  117. Next: integrate START/READY/STOPPED command handling, the child process boundary, bounded
  command monitoring, full scheduler drain and restart recovery. Spending Guard and billing, live
  verification, account UI, release workflows and M2 user review remain open. No provider call,
  account mutation, or paid action is included.

## 116. M2 quota observation failure handling accepted (2026-11-06)

- Source commits `ed8b8c4` and review fix `c7f104c` on `fix/product-quota-observation` add a
  sanitized `OBSERVATION_FAILED` result when selection has no eligible Agent and at least one
  quota observation failed, returned malformed data, or had UNKNOWN availability/billing.
  ProductRunner does not record a quota wait or start another Attempt for this result, while a
  separately observed eligible account can still proceed. Confirmed ineligible readings retain
  their normal quota-wait behavior.
- The review fix preserves an account hash learned from a structured UNKNOWN result for internal
  shared-account deduplication, including provider-failure alternate selection, without exposing
  it in diagnostics. Independent review reproduced and then approved the shared-account regression.
- Focused ProductRunner tests passed 137 cases. Ruff check/format and `mypy src tests` passed on
  224 source files; diff checks passed. The full suite was not run. Owner-level retry backoff and
  sanitized diagnostics remain part of owner integration. Live billing and M2 acceptance remain
  open; no live provider or account operation occurred.

## 117. M2 Product generation dispatch and STOP fence accepted (2026-11-06)

- Source commits `45b8c16`, `40fb960` and `3dab8cd` on
  `feat/product-runtime-generation-binding` add `ProductRuntimeGeneration` over an already-open
  fake-only resource handle and an already-claimed RUNNING owner identity. It creates one
  `GenerationDispatchHandoff`, binds every Project runner to that exact handoff and generation,
  and accepts an optional process boundary for recovery.
- Each adapter handoff checks the held `LocalOwnerLock` against the exact state-root path and
  pinned device/inode, checks current process identity and durable RUNNING owner state, verifies
  resource pins, and revalidates the pinned manifest inside the shared fence. A changed manifest
  durably requests `RECOVERY_REQUIRED` and signals cancellation before the callback refuses the
  send. If recovery persistence or any resource/lock/control check is uncertain, dispatch remains
  fenced and the failure latch prevents a later STOP success.
- STOP uses the same handoff object to commit `BEGIN_STOP`. Cancellation is signaled only after the
  write returns successfully; a pre-commit refusal leaves cancellation unset and permanently fences
  that generation. The type exposes no `ConfirmStop` operation; a future owner must prove the full
  Task, provider and store drain before it can acknowledge STOPPED.
- Independent review first found that a valid lock from an unrelated root could authorize a send.
  The final source adds `LocalOwnerLock.validate_for_root` and rejects the reproduced wrong-root
  case at generation construction. It also confirmed STOP-before-cancellation ordering and the
  no-false-STOPPED boundary.
- Focused local-owner, resource, generation and dispatch tests passed 85 cases. Ruff, format,
  strict mypy on touched files, diff and ASCII checks passed. No full suite was run. No process
  launcher, parent controller, command monitor, scheduler loop or full restart integration is
  implemented; no live provider or account operation occurred.

## 118. M2 Product Runtime control-only command registration implemented (2026-11-06)

- `feat/product-runtime-command-service` adds `ProductRuntimeCommandService`, an
  existing-only caller boundary that reads the pinned manifest and fixed control journal without
  opening the other six stores or resource directories. It checks exact Runtime ID, SQLite format,
  full Runtime control metadata, and `PRODUCT_DISPATCH` mode before creating a store handle.
- The service revalidates the manifest, state-root identity, and control database identity before
  each write, then registers a validated immutable START/STOP command with `RegisterCommand`.
  Stale expected-revision conflicts get at most three attempts; semantic conflicts propagate. It
  does not spawn or terminate processes, acquire owner locks, monitor lifecycle outcomes, or expose
  `ConfirmStop`.
- Focused command-service tests cover control-only opening, missing resources, wrong mode and
  Runtime identity, symlink refusal, START/STOP and duplicate registration, mismatched command
  identity, manifest change and unsafe permission refusal, bounded stale retries, semantic refusal
  without retry, absent-file no-create, and deterministic replacement by an empty database after
  preflight without DDL or byte changes. The combined command-service, control, and
  resource-factory test command passed 109 tests. Ruff check/format, strict mypy on touched Python
  files, diff and ASCII checks passed. The full suite was not run. This is command
  registration only; Product process ownership, command completion, process boundaries,
  restart/drain integration, and full M2 acceptance remain open.

## 119. M2 Product Runtime child START handshake implemented (2026-11-06)

- `feat/product-runtime-startup` adds `start_product_runtime`, a synchronous fake-only child
  bootstrap for one already registered START command. It requires the pre-existing owner lock and
  pre-provisioned Product resource set, checks exact Runtime/mode/command/target identity and
  refuses nonterminal prior owners or recovery fences without a control write.
- After preflight it records `CLAIM_START` with a fresh owner token and current process identity,
  then `READY`. It returns the matching `ProductRuntimeGeneration` only after READY; the generation
  retains the held owner lock and shares its dispatch handoff across Project runners. Startup does
  not visit Tasks, launch processes, or provide STOPPED/ConfirmStop. On post-claim failure it tries
  to record `RECOVERY_REQUIRED` and never writes false FAILED or STOPPED.
- The resource factory now opens its control store with `existing_only=True`, preserving the
  existing-only boundary if a file is replaced after preflight. Deterministic tests cover empty-file
  replacement refusal, successful START, missing lock/resources, wrong Runtime/mode/command/target,
  nonterminal owner refusal, concurrent startup, retained lock with no public release API,
  ambiguous CLAIM_START reconciliation, and post-READY failure recovery.
  `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py tests/unit/test_local_owner.py tests/unit/test_product_dispatch.py tests/unit/test_product_runtime_command_service.py tests/unit/test_sqlite_runtime_control.py`
  passed 155 tests. Ruff check/format, strict mypy on the four touched Python files, diff, ASCII,
  and documentation-link checks passed. Parent process ownership, scheduler execution, STOP/drain
  and abandoned-generation recovery remain open; no provider or account action is included.

## 120. M2 Product Runtime owner loop and STOP drain implemented (2026-11-06)

- `feat/product-runtime-owner-loop` adds a fake-only in-process `ProductRuntimeOwnerLoop` for an
  already READY `ProductRuntimeGeneration`. It creates one scheduler over the generation's exact
  Project bindings and active-owner gate. An atomic one-time generation claim rejects a second
  loop without mutation. Each loop begins command history at the first page, bounds command page
  work per poll, permits at most one active scheduler visit, and waits at least one configured
  poll interval between completed visits to prevent busy polling.
- Before another visit it scans to the observed command-history end. A currently pending STOP must
  match the exact Runtime and generation. The loop calls the shared generation STOP handoff,
  signals cancellation only after BEGIN_STOP, and waits for the active scheduler visit to settle
  before ConfirmStop. It then revalidates the held owner lock, root/resources, process identity,
  exact durable STOPPING state and command, and verifies the receipt plus terminal STOPPED state.
- Scheduler/control/page uncertainty, cancellation, or a drain deadline latches the generation
  closed, attempts fixed-reason RECOVERY_REQUIRED, and never confirms STOPPED without a complete
  drain. On a deadline or caller cancellation, the owner call remains pending until locally owned
  scheduler/handoff tasks settle; the owner lock remains held. Ambiguous final state returns
  UNKNOWN. No arbitrary exception text is persisted.
- Deterministic fake-scheduler tests cover pending STOP before any visit, STOP during a visit with
  cancellation and full drain before confirmation, page failure recovery, bounded pagination and
  cursor restart, cancellation drain, drain deadline lock retention, competing coordinators, idle
  polling delay, and verified terminal state.
  The focused resource-factory, Product Runtime resource, scheduler, dispatch, local-owner and
  SQLite control tests passed 177 cases. Ruff, format, strict mypy on touched Python files, diff,
  ASCII and documentation checks passed; the full suite was not run.
- This slice is only an in-process fake-backed owner loop. Detached process ownership, process
  containment, abandoned-generation recovery, restart integration, live Codex execution and M2
  exit remain open. No Product Runtime process or live provider was launched; no paid action or
  account mutation occurred.

## 121. M2 Product Runtime child process entrypoint implemented (2026-11-06)

- `feat/product-runtime-process-entrypoint` adds the fixed module entrypoint
  `python -m agent_harness.runtime.product_owner_process`. Its only required arguments are the
  canonical state root, Runtime ID and registered START command ID. It composes
  `start_product_runtime` with `ProductRuntimeOwnerLoop.run_until_stopped`; imports perform no
  Runtime work.
- The entrypoint accepts no executable, provider, profile or environment-discovery options. It
  uses only the existing fake-only resource composition. Exit code zero requires the loop's
  verified durable STOPPED result; errors and unresolved outcomes produce a fixed sanitized
  message and nonzero exit. The child retains its generation and owner lock until it exits. Normal
  shutdown uses the durable STOP command; the entrypoint adds no PID signaling or termination path.
- A real subprocess test launches the exact module with an explicit minimal environment, observes
  RUNNING/READY, registers a matching STOP, and verifies child exit, STOPPED, successful command
  receipt, ignored wrong-generation STOP, and owner-lock release. It also verifies import-only
  execution is read-only and startup refusal is sanitized and leaves the head unchanged.
- `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py
  tests/unit/test_product_runtime_resources.py tests/unit/test_product_runtime_scheduler.py
  tests/unit/test_product_dispatch.py tests/unit/test_local_owner.py
  tests/unit/test_sqlite_runtime_control.py` passed 179 tests. Ruff check/format, strict mypy on
  touched Python files, diff, ASCII and the Master Plan anchor check passed; the full suite was not
  run.
- This is a child entrypoint only. Parent/controller integration, process containment, abandoned-
  generation recovery and restart integration, live provider execution, paid actions, account
  operations and M2 exit remain open. No provider or account action is included.

## 122. M2 Product Runtime parent process controller protocol accepted (2026-11-06)

- The child entrypoint is now independently accepted, but no parent currently launches or observes
  it. The accepted [parent controller protocol](PRODUCT_RUNTIME_PROCESS_CONTROLLER_PROTOCOL.md)
  defines control-only START/STOP registration and readback, fixed isolated Python launch, bounded
  process observation, a parent-to-child root/manifest/control identity binding before
  `CLAIM_START`, honest timeout results, and no PID signaling or automatic retry.
- The controller would retain only Popen handles it created. Child START/STOP transitions remain
  authoritative in the existing journal; the parent cannot claim readiness or clean STOPPED from
  command intent, process exit, terminal history, or a free lock alone. Same-command concurrent
  launches remain bounded by the existing child lock and exact generation claim.
- Independent review rejected the first draft because a root or pinned file could be replaced
  between parent validation and child open. The accepted revision binds the exact root inode,
  manifest inode/digest, and control database inode and requires child comparison before
  `CLAIM_START`. Implementation must pass this binding into startup; a separate precheck would
  retain the race.
- The controller implementation and parent-process integration have not started. Process-tree
  containment,
  abandoned-generation recovery, automatic restart, live provider execution and full M2 acceptance
  remain separate gates.

## 123. M2 Product Runtime parent process controller implemented (2026-11-06)

- `feat/product-runtime-process-controller` implements the fake-only control surface
  `ProductRuntimeProcessController(state_root, runtime_id)` with START registration, STOP
  observation and read-only inspection. It revalidates the existing control-only service, uses
  bounded registration and observation intervals, and launches only the fixed installed child
  module in isolated Python mode with an empty environment and DEVNULL stdio.
- Before launch, the parent pins root device/inode, manifest device/inode/digest and control
  database device/inode. `start_product_runtime` requires that binding and compares it with the
  resources it actually opened before allocating an owner generation or claiming START. The
  binding accepts the unsigned 64-bit filesystem identity range. The frozen command deadline is
  rechecked after binding and again immediately before Popen, after installed-package validation
  and launch argument construction.
- The controller retains and reaps only its own Popen candidates. It binds one to the durable owner
  only after successful START, matching owner identity and PID, and fresh exact process MATCH.
  Concurrent candidates cannot use a losing process exit as evidence for the owner. A successful
  STOP result requires its successful durable record, STOPPED owner, owner exit evidence, and a free
  lock. A controller without the matching handle needs a fresh non-MATCH process observation and
  available lock; a zombie/MATCH observation remains unresolved until its owning controller reaps
  it. No PID is adopted or signaled.
- Real child integration tests cover START/STOP, competing same-command candidates, losing-parent
  observation and actual replacement of the root, manifest or control file before child open. Each
  replacement refuses before generation claim or dispatch and leaves the registered command
  pending. Focused command-service, resource-factory, resource, scheduler, dispatch, local-owner and
  control-journal suites passed 203 tests. Ruff, format, strict mypy on touched source files, diff,
  ASCII and link checks passed.
- This remains fake-only parent process control. It does not provide process-tree containment,
  abandoned-generation recovery, automatic restart, live provider execution, billing or account
  actions. Restart integration, M2 exit and live acceptance remain open.

## 124. M2 Product Runtime abandoned-generation recovery protocol accepted (2026-11-06)

- An independent design review found that the accepted parent-to-child binding covers only the
  state root, manifest, and control database. It cannot prove continuity of the Task, execution,
  invocation, artifact, configuration, catalog, fixed-directory, or per-Task workspace evidence.
- The accepted [abandoned-generation recovery protocol](PRODUCT_RUNTIME_RECOVERY_PROTOCOL.md)
  defines a complete fixed-resource digest, generation-bound persistence, Task-specific workspace
  identity checks, durable recovery-only fencing, a full recovery-only Task scan, typed safe-to-park
  versus global-boundary-blocked outcomes, and a durable completion transition before ClaimStart.
- Status: accepted design after independent decision review. The current process controller remains
  fake-only and does not recover abandoned generations. No recovery or restart integration is
  implemented, and M2 remains open.

## 125. M2 Product Runtime fixed-resource provenance implemented (2026-11-06)

- `feat/product-runtime-resource-provenance` implements the first fixed-resource dependency of
  the accepted recovery protocol. A versioned canonical digest binds the state root, exact
  manifest, all seven SQLite stores, owner lock, pre-provisioned fixed directories, Runtime ID,
  Project set and PRODUCT_DISPATCH mode.
- The parent computes the digest through safe metadata reads only and continues to open just the
  control journal. The child compares the parent-pinned digest with the resource set it opened
  before owner mutation or CLAIM_START. The control journal atomically stores it with a Product
  owner and retains it through owner revisions. Product recovery operations require equality.
- Product Runtime resource reconstruction refuses missing fixed directories without creating or
  repairing them. Generic WorkspaceManager, ProductRunner and QuotaWaitRegistry callers retain
  their default directory-creation behavior. EMPTY_OWNER_ONLY and FIXTURE_DISPATCH omit absent
  optional digest fields and preserve their request and owner-history bytes.
- Focused tests cover digest changes, fixed-resource no-create behavior, parent-child replacement
  races, Product digest retention/recovery checks, and exact existing-mode payload compatibility.
- Status: independently accepted after Sol source review. The focused runtime/resource suite passed
  430 tests; the independent review passed 36 decisive tests and verified exact base/candidate
  database-byte equality for EMPTY_OWNER_ONLY and FIXTURE_DISPATCH, plus refusal of legacy Product
  recovery without writes. The follow-up re-review passed 3 tests. Ruff check/format, strict mypy on
  touched source, ASCII/local-link checks and diff checks passed.
- This slice does not implement Task-specific workspace identity, abandoned-generation recovery,
  restart integration, process containment, live providers or M2 exit.

## 126. M2 Product Task workspace identity implemented and accepted (2026-11-07)

- Commits `b5e1d4b` and `a2a6d3e` add Product-only workspace provenance to `WorkspaceRecord`:
  bounded device/inode identities for the Task worktree, worktree Git directory, configured source
  repository, and source repository Git directory. Product validation checks every retained
  identity and both the worktree and source repository Git locators. Non-Product workspace bytes
  and behavior remain unchanged.
- `ProductRunner.recover()` validates workspace binding before recovery and before a READY result,
  so a replaced workspace or repository cannot pass the scheduler's forward-progress gate.
- Focused workspace/recovery tests passed 163 cases. Independent Sol review approved the change
  after reproducing and fixing a separate-Git-directory source locator bypass; five targeted tests
  and a 20-case real-Git mutation/access probe passed. Ruff check/format, strict mypy on touched
  source, ASCII/local-link checks and diff checks passed.
- This accepted Task-specific workspace identity only. At that point, the full abandoned-generation
  scan, completion marker/retry scan, process-boundary integration, restart, live execution and full M2
  acceptance remained open. The subsequent recovery implementation is recorded in section 128.

## 127. M2 offline Codex subscription turn guard implemented and accepted (2026-11-07)

- Commits `cde73b0`, `accc63e`, and `65c55e5` implement a same-client quota/billing preflight before
  thread or turn start, conservative checks of each in-turn rate-limit notification, and a latched
  guard stop that interrupts before one bounded confirmation read. Sparse notifications must prove
  their own billing metadata; cached preflight metadata is not merged into them. Secondary-bucket
  and malformed reached signals stop the turn without inventing verified primary quota exhaustion.
- Confirmation text retains only a fixed sanitized classification. A zero remaining deadline skips
  confirmation as unavailable and still returns the latched guard failure. Existing action outcomes
  and process cleanup remain authoritative.
- Independent review approved the implementation after a deterministic timeout probe found and
  blocked the zero-timeout client call. The branch passed 370 focused Codex adapter/quota/runner
  tests before the final fix; the final fix passed 179 adapter tests and 4 deadline/confirmation
  cases. Independent review ran 22 guard-focused cases and 3 re-review cases. Ruff check/format,
  targeted strict mypy, ASCII/link checks and diff checks passed.
- This is offline implementation evidence only. No live provider turn or account operation occurred;
  actual billing behavior, full action mediation, live acceptance and full M2 exit remain open.

## 128. M2 Product Runtime abandoned-generation recovery scan implemented and accepted (2026-11-07)

- `feat/product-abandoned-recovery` adds a recovery-only coordinator before Product `CLAIM_START`.
  It validates the exact resource digest and prior owner identity, observes the old process, and
  proceeds only for ABSENT or DIFFERENT_IDENTITY. It persists the `RECOVERY_REQUIRED` fence before
  the Task scan and keeps START pending on uncertainty.
- The coordinator scans every configured Project from its first bounded page through the end and
  calls only `ProductRunner.recover()` for nonterminal PRODUCT Tasks. It does not invoke the normal
  scheduler, `run()`, quota-wait visits, quota observation, or provider adapters. Per-Task recovery
  retains the workspace-identity validation, including READY results. Typed process-boundary evidence
  permits a safely parked Task only after an empty boundary was proven; missing evidence is globally
  unsafe.
- After a complete safe scan, the old owner is sealed as FAILED while `recovery_only` and its digest
  remain. A child retry after the marker re-observes the old process and repeats the full scan before
  claim. Resource digest and control state are revalidated before `CLAIM_START`. An injected
  ProcessBoundary is retained by the claimed generation; the fixed child entrypoint currently supplies
  none, so unresolved dispatched Attempts remain fenced and the exact START stays pending. No process
  is signaled, adopted, or claimed contained.
- Independent review approved the change. The focused author suite passed 184 tests; independent review
  passed 185 focused tests and a real-store probe confirming that Task-page failure preserves the
  recovery fence, pending START and generation, while retry scans every Project before claim. Ruff
  check/format, targeted strict mypy, ASCII/link and diff checks passed. The full repository suite was
  not run.
- This accepts only the offline recovery scan. Process-boundary provision for the fixed child,
  end-to-end restart acceptance, live provider execution, billing, account UI, release workflows and
  full M2 exit remain open.

## 129. M2 D9 durable Codex session-binding foundation implemented and accepted (2026-11-07)

- Product invocation-store format 3 adds a nullable queryable `provider_session_ref`. Existing
  formats 1 and 2 retain their schemas and receipt serialization. The explicit v2-to-v3 migrator
  validates the old schema, every invocation and live-action journal, backfills only validated
  receipt result references, preserves raw plan/record/digest and live-action rows, validates the
  exact v3 state, and rolls back on any failure. Ordinary store construction never migrates.
- Product resource opening accepts invocation format 2 only as a migration source, after all
  database preflight and Product binding checks; it explicitly migrates that store and opens format
  3. Existing format 3 stores open directly. Other database formats are not changed.
- ProductRunner passes an Attempt-scoped session-binding journal to adapters that declare the hook.
  Codex calls it after `thread/start` returns a valid ID and effective settings pass, before any
  `turn/start`. With `GenerationDispatchHandoff`, binding is allowed while the invocation is
  PLANNED; the owner dispatch marker remains fenced at the actual `turn/start` send. A callback
  failure prevents `turn/start`. Bindings are idempotent for the same reference, reject conflicts
  and terminal invocations, and retained terminal references must agree with any pre-turn binding.
  A response without a session reference does not erase a prior binding.
- This is only the offline persistence and pre-turn binding foundation. `thread/resume` remains
  unsupported, Developer-mediated `thread/resume` remains denied, and integrated M2-07/08, real
  provider owner integration, live checks, Reviewer/Tester workflow, account UI, release workflows
  and M2 exit remain open. No provider/model/account/live operation occurred.
- The focused offline matrix passed 619 tests across invocation storage, Codex adapter and ProductRunner,
  owner handoff/recovery, resource factory, and method policy. After the final lineage guard, eight
  migration/session tests and the owner-fenced Codex handoff regression passed. Locked Ruff check,
  formatting, strict mypy (`src tests`), diff and ASCII checks passed. Independent Sol review approved
  the implementation and rechecked the handoff, lineage, column/receipt consistency, and migration
  path failure cases.

## 130. M2 D9 checkpoint continuation implemented offline (2026-11-07)

- ProductRunner now fails closed when a later Attempt cannot inspect its Task workspace. The
  sanitized conflict occurs before invocation registration and adapter dispatch.
- Workspace inspection returns a bounded actual diff against the recorded base in addition to
  status, commits and diff stat. Later Attempts receive this diff and the previous final message
  when recorded, with current pinned Task instructions.
- Same-profile retries use a fresh Codex `thread/start`; the retained `provider_session_ref` remains
  queryable audit evidence. No `thread/resume` is implemented, and session files are not copied or
  linked between profiles.
- Focused unit tests cover diff content/bounds and fail-closed continuation. Offline Codex fake-server
  integration coverage checks two fresh thread starts, two retained session references and no resume.
  This slice does not claim native resume, live execution or M2 completion. No provider, model or
  account operation occurred.

## 131. M2 generation-pinned provider recovery design proposed (2026-11-07)

- The accepted abandoned-generation scan remains fenced when it cannot prove provider process
  containment. Current Codex scope units are not durably bound to a Runtime generation or exact
  Attempt, and the fixed Product child supplies no ProcessBoundary.
- `docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md` defines a generation-pinned, secret-free
  provider recovery capsule and an append-only exact scope-unit intent/observation journal. Recovery
  would stop only the recorded and verified unit, require fresh complete cgroup and profile-lock
  proof, and keep missing, legacy, or mismatched evidence fenced.
- Status: design independently accepted. No provider composition is wired to the fixed child; it
  remains fake-only. No provider, model, account, or paid operation occurred. M2 restart acceptance
  remains open.

## 132. M2 Codex recovery capsule contract and capture implemented offline (2026-11-07)

- `feat/m2-codex-recovery-capsule-contract` adds the Codex-specific immutable v1 capsule model,
  bounded canonical ASCII JSON and SHA-256 codec, explicit capture from Codex scope/client settings
  and a bounded profile set, and no-follow physical identity verification. Executable identities
  bind content digests; paths, profiles, memberships and payload have explicit limits.
- Eight focused disposable-path tests cover deterministic capture/encoding, digest and
  canonical-input rejection, scope/profile validation, changed executable bytes, symlink
  and FIFO replacement, and wrong-owner/wrong-mode physical identities. Ruff check/format and
  strict mypy on touched source/tests pass; the full repository suite was not run.
- This is a pure contract/capture implementation slice and is pending independent acceptance. It
  adds no persistence, ClaimStart digest binding, invocation-store migration, scope-unit journal,
  process-boundary wiring, fixed-child composition or Runtime recovery. The Product child remains
  fake-only; live provider operations and M2 restart acceptance remain open.

## 133. M2 Product recovery capsule store and process-use schema implemented offline (2026-11-07)

- Invocation-store format 4 is one complete schema: immutable generation capsules plus the
  immutable process-use parent and event tables, composite capsule foreign key, lookup indexes,
  bounded typed fields and update/delete rejection triggers. Intent payloads retain task invocation
  identity or a separate quota-observation identity; observed events retain manager invocation and
  cgroup identity. No process-use API or transition logic was added.
- The provider-neutral invocation store stores opaque bounded ASCII capsule bytes, computes and
  verifies SHA-256, and supports exact retries while conflicting on different bytes for the same
  Runtime/generation. Codex wrappers validate canonical capsule v1 and the storage key, with an
  optional owner-retained digest check on read.
- The explicit atomic v3-to-v4 migration validates invocations, receipts, session bindings,
  live-action chronology and foreign keys before/after; it preserves all prior invocation and
  action row bytes. Product opening preflights all stores before migration, stages v2-to-v3 and
  v3-to-v4 separately with pinned-identity rechecks, and can retry from a valid v3 intermediate.
- `uv run --locked pytest -q tests/unit/test_invocation_store_v4.py tests/unit/test_live_action_journal.py tests/unit/test_codex_recovery_capsule.py` passes 49 tests;
  `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py -k existing_factory`
  passes 17 tests (87 deselected). Ruff check, format check, strict mypy on nine touched
  Python files, diff check and ASCII check pass. The full suite was not run.
- This slice adds no owner ClaimStart capsule binding, dispatch authority, process-boundary wiring,
  fixed-child changes or Runtime recovery. M2 restart acceptance and live provider operations remain
  open.

## 134. M2 Product owner history retains optional recovery-capsule digest (2026-11-07)

- `ProviderRecoveryCapsuleDigest` is a strict lowercase SHA-256 contract field on Product ClaimStart,
  RuntimeOwnerRecord, and RecoverAbandoned. Absent values are omitted from serialization, preserving
  existing EMPTY_OWNER_ONLY, FIXTURE_DISPATCH, and Product payload bytes.
- Product ClaimStart retains exactly its supplied digest in the generation's first owner revision.
  Abandoned recovery requires an exact digest match when one is retained, rejects an unexpected
  digest when none is retained, and carries the original digest through every recovery revision.
  A later generation may supply its own digest and does not inherit the previous owner's digest.
- `uv run --locked pytest -q tests/unit/test_sqlite_runtime_control.py tests/unit/test_runtime_control_history.py tests/unit/test_runtime_contracts.py`
  passes 88 tests; focused Product resource checks pass 3 tests (101 deselected). Ruff check and
  format check pass; strict mypy passes on six touched Python files; diff and ASCII checks pass.
  The full suite was not run.
- The fixed child still supplies no capsule digest, and ClaimStart does not validate or prove capsule
  bytes. Provider-unit journaling, process-boundary recovery authority, live execution, and M2 exit
  remain open.

## 135. M2 provider-neutral process-use journal API implemented offline (2026-11-07)

- Added provider-neutral immutable process-use intent, event, record and page contracts plus the
  `ProcessUseJournalStore` port. The SQLite format-4 store now atomically retains exact intents,
  appends only legal OBSERVED/PROVEN_EMPTY event histories, computes SHA-256 payload digests, and
  supports complete single-record reads and bounded keyset pages over a stable rowid snapshot.
- The store accepts only canonical ASCII JSON objects up to 1 MiB, rejects duplicate keys and
  parser recursion overflow, validates exact retained capsule identity/digest and SQL foreign
  keys, and validates all retained payloads and event histories on retries and reads. The frozen
  v1-v4 schema bytes and migrations are unchanged.
- `uv run --locked pytest -q tests/unit/test_invocation_store_v4.py tests/unit/test_live_action_journal.py`
  passes 53 tests; `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py
  -k existing_factory` passes 17 tests (87 deselected). Ruff check, format check, strict mypy on
  four touched Python files, diff check and ASCII check pass. The full suite was not run.
- Payload meaning remains opaque. Typed Codex evidence validation, owner binding, process wiring,
  fixed-child composition, dispatch and recovery authority remain open; no live operations run.

## 136. M2 Codex process-use intent and OBSERVED payload contracts implemented offline (2026-11-07)

- Sol independently reviewed and approved this slice.
- Added Codex-only discriminated Task Attempt and quota-observation intent models and canonical
  codecs. Typed intent bytes revalidate copied models, bind exactly to the generic process-use
  parent payload, and verify Runtime/generation/capsule digest, selected profile, Task
  Project/profile membership, profile-root/lock identities, manager namespace and all named
  executable identities against the retained capsule.
- Process-use unit identities use a fresh 128-bit random token encoded in the process-use ID and
  validated through the existing `launch.unit_name()` helper. Typed OBSERVED payloads retain the
  exact expected systemd Description (process ID, token, capsule digest), bounded 128-bit
  `InvocationID`, capsule manager namespace and canonical absolute `ControlGroup`. No manager
  incarnation claim is added.
- `uv run --locked pytest -q tests/unit/test_codex_process_use.py tests/unit/test_codex_recovery_capsule.py`
  passes 55 tests. Ruff check, format check, strict mypy on two touched Python files, diff check
  and ASCII check pass. The full suite was not run.
- This slice adds no typed PROVEN_EMPTY acceptance, empty-boundary proof, process execution,
  dispatch, owner recovery authority, fixed-child wiring or live operation. Fresh emptiness and
  recovery coordination remain open.

## 137. M2 Codex locator and PROVEN_EMPTY evidence contracts implemented offline (2026-11-07)

- Added locator-bearing V2 Task/quota intent and OBSERVED contracts retaining resolver version 1,
  exact `codex.slice`, manager ControlGroup root and its capsule-relative `PhysicalIdentity`, exact
  unit component, and the derived expected ControlGroup. Existing locator-free V1 remains explicitly
  unbound and cannot pass the
  authority-facing intent validator or PROVEN_EMPTY validation.
- Added canonical structural PROVEN_EMPTY codecs bound to the generic parent, V2 intent and
  capsule. Evidence checks exact user-manager service/root equations, `/init.scope`, stable
  MainPID/start-time identity, namespace equality, cgroup2 root `/` and capsule-pinned physical
  identity, bracketing exact-unit absent or exact verified stopped-unit observations, and absent or
  exact-path populated-zero subtree results. A stopped unit can be garbage-collected between
  snapshots but cannot appear after an absent snapshot.
  An explicitly pruned empty ControlGroup requires an independently ABSENT subtree; empty-to-exact
  reappearance is rejected. Fresh before/after manager-root identities must both match V2 intent; a
  missing or replaced root remains unresolved. Prior OBSERVED invocation/control-group identity
  must match when supplied.
- Sol independently reviewed and approved this implementation.
- `uv run --locked pytest -q tests/unit/test_codex_process_use.py tests/unit/test_codex_recovery_capsule.py`
  passes 131 tests. Ruff check, format check, strict mypy on the two touched Python files, diff check
  and ASCII check pass. The full suite was not run.
- V2 version fields and the zero-population value use strict integer validation. PROVEN_EMPTY
  includes an explicit direct-versus-OBSERVED transition; callers must pass the preceding typed
  observation or `None`, and the recovery coordinator must verify this against journal history.
- This is structural validation only. No systemd/system-bus, `/proc`, mountinfo or cgroup probing,
  freshness checks, lock acquisition, process wiring, fixed-child composition or recovery authority
  was added. Fresh OS observations and all fail-closed operational checks remain open.

## 138. M2 read-only cgroup v2 subtree observer implemented offline (2026-11-07)

- Added a read-only descriptor-based cgroup v2 observer for the capsule-pinned root and the exact
  manager-root/`codex.slice`/unit path retained by a locator-bearing intent. It validates complete
  root and manager-root `PhysicalIdentity` values, parses the fixed production
  `/proc/self/mountinfo` source strictly, requires one cgroup2 mount with root `/` and matching
  device, rejects nested mounts below the pinned root, and compares mount and open-path identities
  across the observation bracket.
- Exact slice/unit absence returns a typed absent result. The exact unit's bounded `cgroup.events`
  parser accepts one `populated` value; zero returns the existing typed exact-path populated-zero
  result, while one returns a separate nonempty type that cannot satisfy PROVEN_EMPTY. Malformed,
  replaced, missing, unreadable or ambiguous facts remain unresolved.
- This slice is implemented and independently reviewed. It establishes local cgroup
  filesystem facts only; it does not verify systemd manager mapping, process absence, freshness,
  lock ownership, or recovery authority. No systemd queries, `/proc/<pid>` checks, Runtime wiring,
  process execution, or live operations were added.
- `uv run --locked pytest -q tests/unit/test_codex_cgroup_v2.py` passes 30 tests;
  `uv run --locked ruff check src/agent_harness/providers/codex/cgroup_v2.py
  tests/unit/test_codex_cgroup_v2.py`, `uv run --locked ruff format --check
  src/agent_harness/providers/codex/cgroup_v2.py tests/unit/test_codex_cgroup_v2.py`, and
  `uv run --locked mypy --strict src/agent_harness/providers/codex/cgroup_v2.py
  tests/unit/test_codex_cgroup_v2.py` pass. Diff and ASCII checks pass. The full suite was not run.

## 139. M2 pinned systemd manager context implemented offline (2026-11-07)

- Added a context-managed read-only observer for the capsule-pinned user manager and exact
  `user@UID.service`. It verifies the capsule-pinned `systemctl` bytes and executes an immutable
  sealed snapshot with an explicit minimal environment, strict property parsing, bounded output and
  timeout. It requires matching manager/service ControlGroup roots and an active exact service with
  nonzero MainPID.
- The observer holds pidfd, manager/observer cgroup and mount namespace FDs, the systemctl snapshot
  FD verified after sealing, the capsule Runtime-directory FD chain and manager-root FD chain through
  the caller's async context body. It brackets process start time/state/cgroup, reopens and compares
  namespace paths, rechecks path identities after both manager queries, and fails closed on normal-
  exit mismatch. Runtime UID mismatch, missing properties, PID reuse/exit, replacement, timeout,
  output overflow or cancellation remain unresolved. The trusted local system/user-manager endpoint
  assumption remains.
- The slice does not query the exact Codex scope, acquire a profile lock, combine observations into
  PROVEN_EMPTY, write process-use events, wire the Product child or authorize recovery. No host
  systemd query, provider, model, account or paid operation was run. Sol independently reviewed and
  approved this slice.
- `uv run --locked pytest -q tests/unit/test_codex_manager_context.py` passes 34 tests. Ruff check,
  format check, strict mypy, diff and ASCII checks pass for the two touched Python files. The full
  repository suite was not run.

## 140. M2 recovery capsule v2 contract implemented offline (2026-11-07)

- Added strict format version 2 decoding and capture as a subtype of the v1 public model. V2 adds a
  named, digest-verified `busctl` executable, exact path agreement, and the literal
  `busctl-exact-user-unit-v1` observer protocol identity. Physical capture and verification use the
  same no-follow, stable-file checks, owner and mode validation, single-link rule, and bounded
  digest behavior as the existing executables.
- V1 schema, serialized output and digest behavior are unchanged. V1 does not have exact-unit query
  capability. The opaque store remains unchanged and existing capsule bytes require no migration.
- This slice does not implement the exact-unit observer, notification socket, profile lock, journal,
  PROVEN_EMPTY composition, process wiring, or recovery authority. No host systemd query, provider,
  model, account, paid or external action was run. The full M2 milestone remains open.
- The locator-bearing process-use intent now retains a v2 capsule's named `busctl` executable
  identity during revalidation; unsupported RecoveryCapsule subclasses still fail closed. V1
  process-use payloads keep their existing executable set.
- `uv run --locked pytest -q tests/unit/test_codex_recovery_capsule.py tests/unit/test_codex_process_use.py`
  passes 136 tests. Ruff check and format check, strict mypy for the four touched Python files, diff
  check and ASCII check passed. The full repository suite was not run.

## 141. M2 Codex exact user-unit observer implemented offline (2026-11-07)

- Added a read-only observer requiring the concrete locator-bearing process-use V2 intent, exact
  RecoveryCapsuleV2, and a held manager anchor bound to that capsule digest. It executes the
  digest-verified, sealed snapshot of the capsule-pinned `busctl`, queries only the exact user-manager
  `GetUnit` and nine explicit `Properties.Get` calls sent to `org.freedesktop.systemd1` at the exact
  object path, and strictly validates their D-Bus typed JSON signatures and result shapes. Every
  query uses the controlled `call` verb with automatic start and interactive authorization disabled,
  a required reply, and a D-Bus timeout.
- The query uses a scrubbed environment, a fresh private notification endpoint with kernel child-PID
  credentials, bounded output and timeouts, and no list, introspection, load, start, stop or fallback
  calls. Only authenticated `org.freedesktop.systemd1.NoSuchUnit` from the exact `GetUnit` request
  becomes ABSENT. Typed stopped and pruned-stopped results use the existing contracts.
- systemd v262.1 source establishes JSON values as typed objects with `type` and `data`; arrays and
  structs are arrays, Properties.Get returns one outer `v` containing its typed inner value, and
  object paths serialize as strings. The observer validates the exact `(uo)` Job signature and
  `[0, "/"]` value. It also matches the
  requested unit against `unit_dbus_path_from_name()` and `bus_label_escape()` encoding. See
  [busctl.c](https://raw.githubusercontent.com/systemd/systemd/v262.1/src/busctl/busctl.c),
  [bus-dump-json.c](https://raw.githubusercontent.com/systemd/systemd/v262.1/src/libsystemd/sd-bus/bus-dump-json.c),
  [unit-def.c](https://raw.githubusercontent.com/systemd/systemd/v262.1/src/basic/unit-def.c), and
  [bus-label.c](https://raw.githubusercontent.com/systemd/systemd/v262.1/src/basic/bus-label.c).
- Observations are local read-only facts only. They do not prove process absence, atomicity across
  property calls, nested-cgroup safety, lock ownership, freshness, PROVEN_EMPTY, process
  containment, or recovery authority. No live bus query or provider operation was run.
- `uv run --locked pytest -q tests/unit/test_codex_unit_observer.py
  tests/unit/test_codex_recovery_capsule.py tests/unit/test_codex_process_use.py
  tests/unit/test_codex_manager_context.py` passes 213 tests. Scoped Ruff check/format check, strict
  mypy, `git diff --check`, and ASCII validation of all seven authored files pass. The full
  repository suite and live systemd/busctl queries were not run.

## 142. M2 Codex profile recovery lock implemented offline (2026-11-07)

- Added a standalone primitive that accepts validated concrete v1/v2 recovery capsules and locks
  only a selected profile's exact pre-existing `profile.lock`. It opens the pinned profiles root by
  no-follow path components, opens the profile and lock relative to directory descriptors, checks
  capsule device/inode/owner/mode/kind, runtime ownership, mode 0600 and single-link regular-file
  status, then acquires exclusive nonblocking `flock`.
- Contention has a distinct busy error. The held guard retains root/profile/lock descriptors,
  supports context management and idempotent release, and revalidates named paths and identities
  while the lock remains held. The primitive does not inspect lock-holder PIDs or mutate lock files.
- Offline tests cover v1/v2 success, lock contention and lifetime, unchanged bytes/metadata, absent
  lock, symlink/replacement/hard-link/FIFO, wrong owner/mode, root/profile replacement, capsule
  mismatch and held-guard revalidation.
- This is not wired into recovery and does not establish stop ordering, systemd/cgroup observations,
  `PROVEN_EMPTY`, process absence, journal state or recovery authority. No host service, provider,
  model or account operation was run.
- Focused tests and scoped Ruff, format, strict mypy, diff and ASCII checks passed; full-suite
  verification was not run.

## 143. M2 Codex active exact-unit observation implemented offline (2026-11-07)

- Extended the read-only exact-unit observer with a strict `PRESENT_ACTIVE` result for exactly
  `loaded/active/running`, zero Job, nonzero InvocationID, exact Id/name, intent-bound Description,
  `codex.slice`, and the exact nonempty intent ControlGroup. Invalid, transitional, or mismatched
  states remain unresolved.
- `PRESENT_ACTIVE` is a read-only identity candidate only. The structural `PROVEN_EMPTY` model
  rejects it explicitly; this slice does not stop, signal, adopt, journal, enumerate, wire Runtime,
  or authorize recovery. Existing stopped/absent variants and payload formats are unchanged.
- Offline fake-executable tests cover exact active identity, active state/substate, empty or
  mismatched ControlGroup, pending Job, and rejection from `PROVEN_EMPTY`. No host service,
  provider, model, account, paid or external operation was run.
- Focused tests and scoped Ruff check/format, strict mypy, diff and ASCII checks passed; the full
  repository suite was not run.

## 144. M2 Codex exact-unit stop request implemented offline (2026-11-07)

- Added a standalone recovery-only stop request for a concrete V2 process-use intent. It validates
  the generic parent, exact capsule and anchor binding, obtains a fresh exact-unit observation, and
  returns without mutation for absent or stopped units. For active units it verifies exact intent
  identity, compares retained OBSERVED identity when present, acquires and holds the typed caller
  guard, performs a final fresh observation, then runs the anchor's one fixed systemctl stop
  operation while the guard remains held. An absent or stopped first observation returns `NO_STOP`
  without acquiring the guard; this does not authorize recovery.
- The stop operation uses only the sealed capsule-pinned systemctl descriptor, scrubbed manager
  environment, bounded output, no stdin and the pinned stop timeout. Timeout or cancellation kills
  and reaps the local child. Anchor validation brackets the command. Command completion is not
  evidence of process termination.
- The caller guard is a protocol only; there is no always-true production implementation. The
  caller must already fence the prior owner and every cooperating or delayed launcher, validate
  the complete journal history, ensure one unit-creation attempt per intent and never replay an
  ambiguous launch. Runtime wiring remains gated on enforcing these conditions and testing delayed
  and duplicate-launch failures. The helper does not acquire the profile lock, prove cgroup
  emptiness, establish PROVEN_EMPTY or grant recovery authority.
- Offline focused checks cover no-stop paths, exact active identity, final InvocationID change,
  and guard inputs. No live systemd, provider or Runtime operation was run.
- Focused stopper, manager-context, exact-unit observer and process-use checks pass 211 tests;
  scoped Ruff, format and strict mypy pass. Full-suite verification was not run.

## 145. M2 cgroup v2 observation metadata snapshot implemented offline (2026-11-07)

- Added an additive `observe_cgroup_v2_subtree_snapshot()` API that returns the exact typed subtree
  result together with the validated cgroup2 mount ID, capsule-pinned physical mount-point
  identity, and UTC start/completion timestamps from the same descriptor-based observation pass.
  The existing result-only API and its payload types are unchanged.
- The snapshot retains local filesystem observations needed by the structural
  `CodexProvenEmptyProcessUse` payload. Its timestamp bracket describes only that local read; it
  does not prove systemd mapping, process absence, freshness across observers, profile-lock
  ownership, or recovery authority. No journal write, `PROVEN_EMPTY` composition, Runtime wiring,
  or live host operation is added.
- Offline tests cover ABSENT, populated-empty and populated-nonempty results, exact intent/capsule
  binding, timestamp order, mount metadata, and mount replacement during the observation bracket.
- Focused cgroup observer tests and scoped Ruff, format, strict mypy, diff and ASCII checks passed;
  the full repository suite was not run.

## 146. M2 PROVEN_EMPTY event input preparation implemented offline (2026-11-07)

- Added a pure typed helper that copies and validates one complete provider-neutral process-use
  record against its exact generic parent, locator-bearing V2 intent, and RecoveryCapsuleV2. It
  verifies the stored intent digest and canonical intent bytes, every retained event digest and
  canonical payload, and the full typed history.
- Only an intent-only record may prepare `INTENT_TO_PROVEN_EMPTY` at sequence 1, and only a record
  with one validated V2 `OBSERVED` event may prepare `OBSERVED_TO_PROVEN_EMPTY` at sequence 2.
  Terminal, malformed, digest-mismatched, noncanonical, unsupported, or mismatched histories are
  rejected. The helper validates and canonically encodes the typed evidence before returning a
  `ProviderProcessUseEventInput` with the exact process-use ID.
- The new event timestamp must not precede the intent, stored predecessor, or final exact-unit and
  filesystem evidence times. `CodexObservedProcessUseV2` has no source observation timestamp, so its
  journal `recorded_at` cannot be checked against the original read time and remains audit time.
- The helper does not append to storage, collect or authenticate OS observations, acquire locks,
  enforce owner/launcher fencing, wire Runtime recovery, or grant recovery authority. Event
  preparation remains separate from the operational recovery coordinator.
- Focused Codex process-use tests passed (129); scoped Ruff, format, strict mypy, diff and ASCII
  checks passed. The full repository suite was not run.

## 147. M2 capsule-bound profile scope inventory protocol accepted

- State: the read-only offline directory scanner is implemented in section 149. Offline evidence
  collection, Runtime wiring, and live queries remain open.
- `Manager.ListUnits` is not a safety or completeness inventory. It may be retained only as
  best-effort discovery; any unexpected name it returns can keep recovery fenced, but an empty or
  incomplete result can never prove absence or let recovery pass. The method reports loaded units,
  and caller visibility is not a completeness guarantee. The accepted protocol does not require a
  `ListUnits` query. A future discovery-only use must have its own explicit capsule capability and
  must not widen `busctl-exact-user-unit-v1`.
- The accepted authoritative inventory enumerates direct child cgroup directories of the exact
  `codex.slice` below the capsule-pinned cgroup2 mount and manager ControlGroup root. Open every
  path component relative to held directory descriptors without following symlinks; compare the
  mount and physical identities before and after; and fail closed on races or incomplete reads.
  Direct child directories must be canonical Harness `.scope` names. Unexpected nested `.slice`
  directories, invalid names, ambiguous profile parsing, duplicate names, symlinks, special files,
  or any unrecognized child directory remain unresolved. The traversal is read-only; it does not
  scan inside each scope cgroup because the exact scope's `cgroup.events` `populated` value covers
  its descendants.
- Compare selected-profile scope directory names with the fully validated prior-generation
  process-use journal. Every journaled intent still needs an exact user-manager observation even if
  its cgroup directory is absent. Exact `GetUnit` plus controlled property reads validate each known
  entry; only a known, exact active identity may be passed to the exact-unit stop helper. Any
  unknown selected-profile scope remains fenced and is never stopped or adopted.
- Repeat directory inventory under the prior Runtime owner lock, enforced one-shot and delayed
  launcher fence, and held profile lock before the final boundary decision. Keep final exact-unit
  observations and per-intent cgroup subtree checks. `cgroup.events populated=0` is recursive over
  the scope's descendants, but a directory inventory alone does not establish process absence.
- The accepted V2 extension defines the optional field
  `profile_scope_inventory_protocol: Literal["cgroup-v2-codex-slice-directory-inventory-v1"] | None`.
  Canonical serialization omits it when absent, so new readers accept old V2 capsules and preserve
  their existing canonical bytes and digests. Older strict V2 readers reject, rather than ignore,
  newly captured capability records containing this field. The exact `observer_protocol` remains
  `busctl-exact-user-unit-v1`.
- Section 148 records the optional field implementation and its byte-preservation, opt-in round-trip
  and digest-binding checks. Explicit capture and owner/process-use digest binding remain required.
- The implemented API requires a concrete V2 capsule with the exact capability and revalidates the
  locator-bearing intent. It brackets the exact mount selection with held root/manager/slice and
  direct-child directory identities, two complete slice listings, and no-follow descriptor opens.
  It skips only regular interface files, selects valid scopes for the requested profile, and
  returns a typed UTC snapshot. It is an inventory observation only: no process-absence proof,
  journal write, stop operation, `PROVEN_EMPTY` composition, Runtime wiring or recovery authority.
- Primary-source validation for cgroup-v2 directory enumeration and entry types, descriptor-relative
  race handling, and the systemd scope-to-`codex.slice` path mapping used by supported managers was
  consulted during implementation. The [Linux cgroup v2 documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html)
  describes child cgroups as directories and defines recursive `cgroup.events populated`; the
  [systemd `systemd-run` reference](https://www.freedesktop.org/software/systemd/man/262/systemd-run.html)
  documents `--slice` for assigning a new `.scope` to the requested slice. The future launcher must
  still verify actual placement under `codex.slice` during integration. Scanner implementation and
  its tests require independent review.

## 148. M2 profile-scope inventory capability in capsule V2 implemented offline (2026-11-07)

- Added the optional V2 capsule field
  `profile_scope_inventory_protocol: Literal["cgroup-v2-codex-slice-directory-inventory-v1"] | None`.
  Capture remains opt-in and the existing exact-unit `observer_protocol` is unchanged.
- Canonical capsule serialization omits the field when absent. Existing V2 bytes and digests remain
  unchanged; an explicitly captured capability is serialized and included in the digest. Explicit
  null is noncanonical, unsupported values fail validation, and newly captured records with this
  field are rejected by older strict V2 readers.
- Offline checks cover legacy byte preservation, explicit capability round-trip, digest binding,
  invalid values and unknown fields. No cgroup directory scan, systemd query, journal write,
  `PROVEN_EMPTY` composition, Runtime wiring or recovery authority is implemented.
- Focused recovery-capsule tests and scoped Ruff, format, strict mypy, diff and ASCII checks passed;
  the full repository suite was not run.

## 149. M2 capsule-bound cgroup scope directory inventory implemented offline (2026-11-07)

- Added a typed read-only snapshot API requiring the exact V2 inventory capability and a validated
  locator-bearing process-use intent. It opens the pinned cgroup2 root, manager root, exact
  `codex.slice`, and every direct scope directory relative to retained no-follow descriptors.
- Each direct child is checked: only regular interface files are skipped; directories must parse as
  canonical Harness `.scope` names. Unknown directories, nested slices, malformed names, symlinks,
  special entries, duplicate names, changed listings, path replacement and changed mount identity
  fail closed. Selected entries are filtered by profile while all scope identities are rechecked
  against the pinned cgroup2 device.
- The UTC snapshot records selected unit names and physical identities, slice identity (or typed
  absence), cgroup2 mount ID/root identity and observation bounds. It grants no process-absence,
  journal, stop, `PROVEN_EMPTY`, Runtime or recovery authority. No host query was performed.
- Upstream `systemd-run` documents `--slice` for `.scope` placement. The future launcher still must
  verify exact placement under `codex.slice` during integration.
- Focused cgroup observer tests passed 41 cases; scoped Ruff check/format, mypy, diff and ASCII
  checks passed. Full suite was not run. Independent review remains required.

## 150. M2 Product provider-runtime configuration protocol accepted (2026-11-07)

- Accepted a separate optional `product-provider-runtime.json` design for the fixed Product child.
  It supplies strict explicit Codex runner, scope, app-server client and `busctl` settings while
  leaving `product-runtime.json` v1 byte-for-byte unchanged and fake-only composition in place.
- Every new parent launch will bind either literal `ABSENT` or the exact file-byte SHA-256 in a
  separate required `--provider-runtime-digest` argument. The child must verify the binding before
  CLAIM_START or Task scan and revalidate settings under the generation handoff fence.
- Active settings changes fence further handoffs and require cancel/drain. Abandoned generations
  continue to require their own retained capsule; current settings cannot reconstruct old evidence.
- This is design only. No parser, launch binding, capsule capture, provider adapter, process
  recovery wiring, or live operation was added. Implementation must preserve fixed-resource digest
  and fixture/empty-owner bytes, remain fake-only, and pass independent review.
- Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md).

## 151. M2 Product provider-runtime configuration binding implemented offline (2026-11-07)

- Added strict loading for the optional `product-provider-runtime.json`. It requires the exact
  Codex settings fields and supported CLI version, bounded ASCII paths/strings and numeric limits,
  duplicate/unknown-field rejection, no-follow reads, single-link owner-readable metadata, and
  stable file identity/content checks. ABSENT is distinct from malformed or unsafe files.
- The parent binds ABSENT or exact file-byte SHA-256 using a separate required
  `--provider-runtime-digest` child argument. The child verifies it before Product store opens or
  migrations, Task discovery, or CLAIM_START. The digest is not included in the fixed-resource
  digest; the v1 manifest and EMPTY_OWNER_ONLY/FIXTURE_DISPATCH payloads are unchanged.
- Product resources retain the immutable settings and revalidate them inside the shared generation
  handoff fence. A mismatch durably requires recovery, cancels work, and awaits owner-loop drain.
  The owner does not rewrite RECOVERY_REQUIRED to STOPPING or claim STOPPED; external STOP may
  remain UNKNOWN while recovery is required. Product adapter composition stays fake-only.
- `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py` passes 117 tests;
  the final provider-config selection passes 13 tests. Scoped Ruff lint/format and full
  `uv run --locked mypy src tests` pass (252 files). Independent review APPROVED after 13 focused
  tests, 93 numeric-boundary probes, and handoff/STOP drain probes. Diff/ASCII checks pass. Full
  repository tests and all live provider operations were not run.
- Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md).

## 152. M2 provider-runtime digest retained by future capsule protocol (2026-11-07)

- Independent review found that `CodexRunnerSettings.path` (the app-server PATH) is separate from
  `ScopeSettings.launcher_path` and is not represented in the existing capsule. A changed app-server
  PATH could therefore leave the candidate capsule bytes unchanged and be accepted as an exact
  immutable-store retry after an interrupted claim.
- Accepted an optional V2 capsule `provider_runtime_digest` SHA-256 field. Canonical encoding omits
  it when absent, preserving existing v1/v2 bytes and digests. A new Product capture with provider
  settings must bind the exact validated file digest and match the parent launch pin before reuse
  or CLAIM_START. Legacy capsules remain readable but cannot prove configured-generation identity.
- The immutable store must never overwrite an orphan candidate. A changed configuration digest or
  physical identity fails closed until a separate orphan-retirement protocol exists. No process,
  model, account, paid, or external action is authorized.
- This is an accepted protocol addition only; capsule schema, capture, and ClaimStart wiring remain
  open. Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md).

## 153. M2 RecoveryCapsuleV2 provider-runtime digest field implemented offline (2026-11-07)

- Added optional lowercase SHA-256 `provider_runtime_digest` to RecoveryCapsuleV2 and its explicit
  capture helper. When absent, canonical encoding omits it and preserves all existing v1/v2 bytes
  and digests. A present digest is encoded and changes the capsule digest; explicit JSON null is
  noncanonical. Version 1 shape and fixture bytes are unchanged.
- `uv run --locked pytest -q tests/unit/test_codex_recovery_capsule.py` passes 24 tests. Scoped
  Ruff lint/format and `uv run --locked mypy src tests` pass (252 source files). Diff/ASCII checks
  pass. Independent review APPROVED after 24 focused tests, 10 malformed-value probes, and direct
  legacy V1/V2/inventory-V2 byte comparisons. Product startup capture, exact orphan reuse
  validation, and ClaimStart binding remain open; no provider/model/account operation was run.
- Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md).

## 154. M2 Product generation capsule capture and ClaimStart binding implemented offline (2026-11-07)

- Product START derives configured Codex membership only from manifest Projects, each Project's
  enabled Agent IDs, its manifest Role's latest approved PRODUCT revision, PRODUCT Codex Agents at
  that revision, and enabled Codex CatalogProfiles. Provider ID and each profile root reference
  must exactly match the validated provider-runtime settings. Present settings with no selected
  membership fail before ClaimStart; absent settings keep the capsule digest absent.
- Before ClaimStart, startup captures RecoveryCapsuleV2 from the exact immutable settings
  observation and candidate generation, with its exact provider-runtime digest and accepted
  cgroup-v2 profile-scope inventory capability. It uses the code-owned Runtime UID/username,
  verifies existing physical identities without creating paths, and retains canonical bytes in the
  immutable format-4 invocation capsule store. ClaimStart retains the returned capsule digest.
- Exact byte retries reuse an orphan. Changed settings or physical identity for the same candidate
  conflicts without overwrite. Provider configuration and capsule physical identities are
  revalidated before ClaimStart, so a setting change during capture leaves the START unclaimed.
  Fixed-resource digest construction and fake adapter/quota factories are unchanged.
- Focused resource factory/resources, recovery capsule and invocation-store checks pass 185 tests;
  the final focused Product selection passes 7 tests. Scoped Ruff lint/format and full
  `uv run --locked mypy src tests` pass (252 files). The full suite was not run. No ProcessBoundary,
  abandoned-generation process recovery, Codex dispatch, live provider/model/account operation,
  paid use or external action is implemented or authorized.
- Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md),
  [Product Runtime resources protocol](PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md), and
  [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 155. M2 Product fixed-fake execution basis and recovery implemented offline (2026-11-07)

- New fixed Product START records the code-owned `FIXED_FAKE_V1` basis atomically with the owner
  claim, whether provider-runtime settings are absent or a configured RecoveryCapsuleV2 is retained.
  The basis is strict, optional for legacy decoding, and Product-only. EMPTY_OWNER_ONLY and
  FIXTURE_DISPATCH serialized bytes are unchanged.
- SQLite requires the supported basis on Product claims and exact retained basis plus capsule digest
  on both abandoned-recovery writes. Legacy Product owners without the basis stay fenced; no basis
  is inferred from current settings, orphan capsule bytes, or an empty process journal.
- Before a recovery write or Task scan, configured owners load and validate the exact retained
  capsule bytes, digest, type, Runtime ID, and generation without comparing with today's settings.
  Owners without a capsule digest do not load or create one. A verified fixed-fake owner may use a
  code-owned empty process-boundary proof only for interrupted invocations whose durable request
  identity and Attempt lineage match the fixed fake adapter; foreign or unknown invocations stay
  unresolved before Task mutation. Unknown external-action outcomes still require user
  reconciliation. No Codex adapter, systemd query/stop, paid operation, or external write is enabled.
  Future process-bound recovery requires a separate accepted basis.
- M2 remains open. Full restart acceptance, provider process-boundary integration, live execution,
  and release-candidate review remain unaccepted.
- Focused Runtime control, Product recovery, and retained-capsule tests passed (93); invocation-store
  and RecoveryCapsule tests passed (71). Scoped Ruff lint/format and full
  `uv run --locked mypy src tests` passed (252 source files). `git diff --check` and diff ASCII checks
  passed. The full repository suite was not run.
- Source: [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md),
  [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md), and
  [Product Runtime recovery protocol](PRODUCT_RUNTIME_RECOVERY_PROTOCOL.md).

## 156. M2 standalone Codex process-use launch journaling implemented (2026-11-07)

- Added a context-managed prelaunch manager-root capture for an exact validated V2 capsule. It
  brackets equal user-manager and `user@UID.service` ControlGroup paths, MainPID/start time,
  pidfd, `/init.scope`, mount/cgroup namespaces, Runtime directory, and no-follow cgroup-root
  identities. Its held anchor has no stop capability and revalidates before scope creation and
  before OBSERVED retention.
- The explicit standalone Codex runner/quota settings accept the capsule and format-4 process-use
  journal. Task scopes retain their exact invocation key; quota scopes get a distinct observation
  ID. Both use the same random token in the unit name and Description, and `codex.slice`. The
  canonical typed V2 intent is created and read back before `systemd-run`; exact OBSERVED is
  appended only after confirmed join and exact unit observation. Failures leave an unresolved
  intent and do not trigger retry, adoption, or wildcard stop.
- Journaled launches take only the profile lock, then check profile scopes read-only after capsule
  and scope validation. Any existing scope refuses the new launch without stopping it or writing a
  new intent. Context-free standalone paths retain their prior cleanup behavior.
- This slice is opt-in at standalone Codex composition. Product Runtime still supplies
  no process-use context and remains fixed-fake-only. The standalone profile recovery coordinator
  and `PROVEN_EMPTY` composition are implemented in section 157; Product ProcessBoundary,
  Runtime recovery authority, provider child wiring, and live-provider acceptance remain open.
- The focused change selection passes 247 tests; scoped Ruff and format checks, strict mypy on
  254 source/test files, diff and ASCII checks pass. Importing the selected adapter/quota test
  modules triggers their existing systemd capability probe, so that selection is not wholly
  offline. A broader combined selection included real-systemd scope tests and had failures under
  overlapping test runs; the four reported test IDs passed when rerun serially. No further
  systemd-backed checks were run. The full repository suite was not run.
- Source: [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 157. M2 standalone Codex profile recovery coordinator implemented offline (2026-11-07)

- Added a standalone profile-scoped coordinator that pages the complete Runtime/generation process
  journal, validates every selected-profile V2 intent and complete event history, and accepts only
  a caller-supplied Runtime recovery fence plus explicit `RecoveryStopGuard`. It grants no Product
  Runtime authority and is not wired into Product Runtime.
- For unresolved records it observes each exact unit and requests stop only for a verified active
  unit. It requires an initial complete empty cgroup snapshot for every unresolved intent before
  acquiring the exact pre-existing profile lock once. Lock contention, mismatched or active units,
  nonempty/incomplete cgroups, changed mount identity, malformed histories, or unknown profile
  scope directories leave all not-yet-appended records unresolved. No wildcard stop, PID action,
  unit adoption or intent replay is performed.
- With the profile lock and caller fence held, it freshly checks every record, including already
  terminal records from a prior partial append. Terminal proofs are validated and idempotently
  skipped; terminal units are never stopped or rewritten. The final complete profile inventory
  must be a subset of the known intent unit names. Valid unresolved histories receive the exact
  next `PROVEN_EMPTY` event, which is acknowledged and read back before the lock is released.
- Twenty-four offline tests across the recovery and journaled-launch modules cover guarded stop
  ordering, unknown-scope refusal, inherited-lock
  contention including a delayed local subprocess that keeps the inherited lock after an initially
  absent unit and empty snapshot, full history validation, paginated two-record recovery, terminal
  fresh checks, idempotent continuation after partial append, and refusal of a reconstructed
  duplicate process-use ID before a second spawn. No host systemd, bus, provider, account, model,
  network or Product Runtime operation was used.
- `uv run --locked pytest -q tests/unit/test_codex_process_use_recovery.py tests/unit/test_codex_process_use_launch.py`
  passes 24 tests. Scoped Ruff lint/format, full `uv run --locked mypy src tests` (256 files), diff
  and ASCII checks pass. The full repository suite was not run. Independent review approved the
  coordinator and failure evidence on 2026-11-07.
- The tests establish the delayed-launch lock fence and durable duplicate-ID refusal for the
  standalone offline APIs; they do not wire recovery into Product Runtime or grant its authority.
- Source: [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 158. M2 Codex process-bound execution basis contract added offline (2026-11-07)

- Extended the durable Product owner and control-operation contracts with
  `CODEX_PROCESS_BOUND_V1`, alongside `FIXED_FAKE_V1`. The process-bound basis requires an exact
  retained RecoveryCapsuleV2 digest; Product CLAIM_START rejects it without one. Recovery writes
  preserve and match the retained basis and capsule digest exactly.
- Tests prove a process-bound claim with a capsule is retained, missing capsule data is rejected,
  and recovery refuses mismatched basis or digest. Existing fixed-fake behavior and non-Product
  canonical bytes remain unchanged.
- Current Product startup continues to select only `FIXED_FAKE_V1`. The process-bound basis grants
  no provider-dispatch, action, or spending authority; its existing-owner recovery-only wiring is
  recorded in section 160.
- Focused SQLite runtime-control tests, scoped Ruff/format, full mypy, diff and ASCII checks pass.
  The full repository suite was not run.
- Source: [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 159. Remaining M2 and M3-M7 delivery maps reviewed (2026-11-07)

- Documentation source `9da6008`, based on `develop` at `d5f7785`, adds the
  [remaining M2 map](M2_DELIVERY_PLAN.md) with 14 work cards and explicit coverage of
  M2-01 through M2-10, plus the [M3-M7 map](POST_M2_DELIVERY_PLAN.md) with 21 later
  slices. Both identify dependencies, ownership boundaries, required failure evidence,
  acceptance gates and user-owned decisions. Exact-file briefs still precede dispatch.
- README, this plan's current status, the architecture register and M2 integration
  navigation now point to the maps. Historical delivery evidence remains intact.
  M3 is gated on M2 exit; M7 migration remains conditional on measured need.
- Independent decision review approved the change after correcting the M4 entry
  self-dependency. M4 contract work starts from existing provider foundations;
  extension-specific contracts and actual enforcement precede dependent registration.
- Structural checks passed for six ASCII documents, balanced code fences, 424 local
  file/heading links, unique slice IDs, M2 outcome coverage and M3-M7 sections.
  `git diff --check` passed. Application tests and builds were not run for this
  documentation-only change. No Runtime, provider, Role, account or live-model
  operation was performed; no milestone implementation or acceptance is advanced.

## 160. M2 Product recovery-only wiring for Codex process-bound owners (2026-11-07)

- Product recovery now accepts an existing `CODEX_PROCESS_BOUND_V1` owner only with its exact
  retained RecoveryCapsuleV2 and provider invocation journal. It preflights the complete bounded
  generation journal, requiring stable cursor watermarks, unique IDs, exact Runtime/generation and
  capsule digest identity, Codex provider identity, and profile membership limited to the capsule.
  Every capsule profile must have at least one process-use record; no empty-boundary proof is
  inferred from absent history.
- Before each per-profile coordinator call, Product holds the existing LocalOwnerLock and durable
  recovery-only owner identity. Its RecoveryOwnerFence and RecoveryStopGuard revalidate that same
  lock and exact owner/basis/capsule identity without reacquiring the owner lock. All profile
  coordinators complete before Project scans; coordinator, journal, capsule or owner uncertainty
  returns GLOBAL_UNSAFE and prevents scan and recovery completion.
- This gate proves profile process-use boundaries before scanning, but does not pass a Codex
  `ProcessBoundary` to `_scan_projects` or Task reconciliation. The focused test mocks the scan, so
  Codex Task restart acceptance remains open.
- New Product startup claims remain `FIXED_FAKE_V1`; this slice does not change startup selection,
  fake adapter dispatch, child composition, Codex launch, live execution, action authority or
  spending. ProductRecovery remains recovery-only for existing process-bound owners.
- `uv run --locked pytest -q tests/unit/test_product_runtime_recovery.py` passes 13 tests, including
  coordinator order, exact capsule/journal binding, failure and empty-profile refusal, foreign
  journal-profile refusal, and unchanged fixed-fake behavior. Scoped Ruff/format, full mypy, diff
  and ASCII checks pass. The full suite was not run.
- Source: [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 161. M2 typed Task/Attempt process-boundary binding implemented offline (2026-11-07)

- Added an additive typed boundary request/proof and trusted owner context in
  `core/product_runner_types.py`. Requests bind Runtime ID, owner generation, capsule digest,
  provider/profile IDs, and the complete ProviderInvocationKey including request ID. ProductRunner
  uses this port for both interrupted Attempt recovery and explicit `reconcile_attempt`; a
  configured typed port is authoritative, and malformed, mismatched, missing, unproven or raised
  results never fall back to the compatibility profile-only port.
- After every capsule profile coordinator succeeds, Product recovery collects both newly recovered
  and already-proven IDs. It builds the typed resolver only after that complete pass. For each
  request the resolver revalidates the held owner fence, re-pages the complete generation journal,
  validates each complete history, and requires exactly one terminal `TASK_ATTEMPT` record in the
  current pass with the exact full invocation key and owner/capsule/provider/profile identity. A
  duplicate key across profiles, quota record, absent record, invalid history, changed journal or
  changed owner fails closed. Historical terminal records outside this coordinator pass cannot
  satisfy a request. `_scan_projects` passes the typed port into ProductRunner and disables the
  fixed-fake automatic proof for that scan. Fixed-fake startup and behavior are unchanged.
- Focused tests cover successful typed crash recovery and explicit reconciliation, request echo
  including request ID, missing invocation/record, wrong key/Attempt/generation, duplicate full key
  across profiles, quota-only, corrupt/nonterminal history, owner-fence change, no legacy fallback
  or writes, fixed-fake compatibility, and unknown authorized actions remaining RECOVERING. The
  Product recovery test invokes the resolver with a mocked scan; a separate construction test checks
  `_scan_projects` routes the typed port. Fixed-child Codex launch wiring and end-to-end Codex Task
  restart acceptance remain open.
- `uv run --locked pytest -q tests/unit/test_product_runtime_recovery.py` passes 25 tests;
  `uv run --locked pytest -q tests/unit/test_product_runner_recovery.py` passes 86 tests;
  `uv run --locked pytest -q tests/unit/test_codex_process_use_recovery.py` passes 13 tests.
  Scoped Ruff lint/format and full `uv run --locked mypy src tests` (256 files) pass. The full
  repository suite was not run. Independent Sol implementation review approved with no blocking
  findings.
- Source: [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md)
  and [M2 delivery map](M2_DELIVERY_PLAN.md).

## 162. M2 Product START execution basis bound across parent and child (2026-11-07)

- Product `RuntimeCommand` now optionally stores an execution basis while omitting an absent value
  from serialization, preserving the prior command bytes used by `EMPTY_OWNER_ONLY` and
  `FIXTURE_DISPATCH`. The ordinary Product command service always records `FIXED_FAKE_V1` for
  START and rejects public `CODEX_PROCESS_BOUND_V1` selection.
- The parent binds the basis from the exact pending START and passes it to the fixed child. Child
  startup requires the durable command basis, launch binding basis, fixed-fake selection, resource
  digest, and provider-runtime digest to match before ClaimStart. ClaimStart must repeat the exact
  basis, and SQLite rejects a Product claim whose basis differs from its pending START. STOP cannot
  contain a START execution basis. Missing or mismatched durable bases and launch pins leave the
  command pending and the control head unchanged.
- This slice does not compose Codex Task/quota runners or enable Codex dispatch. M2-P2 as a whole,
  installed-child recovery acceptance, live admission, and M2 exit remain open. Startup remains
  `FIXED_FAKE_V1`.
- Checks: the four focused modules passed 232 tests with `uv run --locked pytest -q
  tests/unit/test_sqlite_runtime_control.py tests/unit/test_runtime_control_history.py
  tests/unit/test_product_runtime_command_service.py
  tests/unit/test_product_runtime_resource_factory.py`. Two additional tests for absent and
  mismatched durable START basis refusal passed. Scoped Ruff check and format check passed;
  `uv run --locked mypy src tests` passed with 256 source files. `git diff --check` and the authored
  file ASCII scan passed. The full repository suite and Codex adapter/quota tests were not run.
- Independent Sol implementation review approved commit `d2c10b0` with no blocking findings. The
  reviewer ran 203 focused offline tests, two fake-child START/STOP/refusal tests, and six
  disposable refusal probes, including wrong claim bases, Product bases in both non-Product modes,
  and absent or mismatched durable START bases. Follow-up commit `291fef8` adds the last two refusal
  cases as regressions and corrects the P2 status text; it changes no production code.
- Source commits: `d2c10b0` and `291fef8`.
- Source: [M2 delivery map](M2_DELIVERY_PLAN.md) and
  [Product Runtime process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).

## 163. M2-P2b active-generation process-use gate contract accepted offline (2026-11-07)

- The accepted P2b contract separates active `RUNNING` Codex process-use authority from prior-owner
  recovery authority. It requires the exact current owner lock/process/generation, the
  `CODEX_PROCESS_BOUND_V1` basis, fixed-resource and provider-runtime pins, and the retained
  `RecoveryCapsuleV2`. Current fixed-fake startup grants no Codex process-use authority.
- It defines a short admission linearization point for exact intent/readback/spawn creation, separate
  from the exclusive Task/quota process-use lease. STOP closes admission without waiting on that
  lease, commits `BEGIN_STOP` under `GenerationDispatchHandoff`, then cancels and drains admitted
  work. Normal `STOPPING` cleanup is distinct from exact-owner `RECOVERY_REQUIRED` cleanup after an
  undrained lease; cleanup stops only a validated exact unit before taking the inherited profile
  lock for final empty evidence. It defines proof consumption arbitration with STOP and preserves
  the Task lock and lease through bounded proof-dependent Task writes.
- Acceptance requirements cover Task and quota process-use identities, exact current-generation
  journal membership, lock order, inherited scope-lock release, STOP/cancellation races, unknown or
  changed process evidence, ambiguous writes, and fresh one-use Task proof consumption. The
  implementation must use disposable fake app-server/profile fixtures. S1/S2, Codex startup
  selection, provider/account/model/paid/live authority remain closed.
- Independent Sol contract review approved the final proposal commit `73cd93e` with no blocking
  findings. The first draft was rejected for admission/STOP linearization, inherited profile-lock
  recovery order, and cleanup authority; the final review confirmed those fixes and the
  phase-specific RUNNING/STOPPING/RECOVERY_REQUIRED cancellation rules.
- This acceptance changes documentation only. `git diff --check`, 7-bit ASCII, link/anchor, and
  stale-status checks passed. No implementation or test suite was run.
- Source commits: `a1e2f4e` and `73cd93e`.
- Source: [accepted active-generation gate contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-active-generation-process-use-gate)
  and [M2 delivery map](M2_DELIVERY_PLAN.md).

## 164. M2-P2b-1 standalone process-use gate implemented and accepted offline (2026-11-07)

- Added `runtime/product_process_use_gate.py`, a standalone async primitive with one exclusive
  generation lease shared by simulated Task and quota work, a separate short admission section,
  and monotonic admission closure that does not wait on an active lifetime lease. New and queued
  leases and post-close admissions refuse after closure. The primitive does not persist intent,
  start a provider, or wire into ProductGeneration or Codex.
- Leases are bound to their acquiring asyncio task. Cross-task admission/release, recursive
  admission, and closing admission from inside its own section fail before waiting. The regression
  caught during independent review is fixed: parent cancellation cannot mask cancellation or leave
  the lifetime lock held. Cancellation and exceptions release both admission and lifetime locks.
- Nine focused asyncio tests cover shared Task/quota exclusion, STOP closure versus admission and
  lifetime, queued lease refusal, pre-close drain, exact-generation and foreign release refusal,
  cancellation/exception cleanup, and recursive-operation refusal. `uv run --locked pytest -q
  tests/unit/test_product_process_use_gate.py` passes 9 tests. Scoped Ruff, format, mypy, diff, and
  ASCII checks pass; the full suite was not run.
- Independent Sol review approved final commit `638029d` after a first review found and the follow-up
  fixed a cross-task cancellation leak. The reviewer reran all nine focused tests. No Product or
  provider integration was performed; startup remains `FIXED_FAKE_V1` and P2 remains incomplete.
  The owner-task mediation contract was separately accepted offline; see section 165.
- Integration caveat: Codex adapter startup and cleanup currently use child asyncio tasks. A
  task-affine lease cannot be passed directly into those children. Future Product runner wiring must
  implement the accepted owner-task mediation in section 165 and prove child drain before release.
  This is open implementation work, not evidence that current composition satisfies P2b.
- Source commits: `72a8239` and `638029d`.
- Source: [M2 delivery map](M2_DELIVERY_PLAN.md),
  [accepted active-generation gate contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-active-generation-process-use-gate),
  and [P2b-2 mediation acceptance](#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07).

## 165. M2-P2b-2 owner-task admission mediation contract accepted offline (2026-11-07)

- Independent Sol review approved the revised owner-task mediation contract on 2026-11-07 with no
  blocking findings. Review follow-ups are recorded in documentation commits `a222c37`, `51d5dcb`,
  and `e847287`.
- The accepted amendment holds the bounded admission section through launcher placement/join,
  exact-unit observation, and exact `OBSERVED` append/readback. It distinguishes that bounded STOP
  wait from the exclusive Task/quota process-use lifetime lease. This amends protocol text only; it
  does not authorize implementation or Codex startup selection.
- The ProductRunner owning task holds the Task lock and task-affine generation lease, runs tracked
  adapter/observer children, and services the typed launch request/reply port inline without a
  detached pump. Task requests bind the full invocation key and Attempt; quota requests bind their
  own observation ID. The parent validates pins and active flock evidence on the exact profile
  file, duplicating the child fd only with verifiable lock capability or using a parent-held lock.
- A parent-owned process supervisor owns AppServer process and scope lifecycle, including protocol
  reader/stderr/watcher tasks, teardown, abort, exact-unit cleanup and joins. The child receives
  restricted protocol streams without process-control methods. Parent duplicate descriptors close
  only after exact scope-empty proof and before terminal cleanup reply; the child then closes its
  original, exits, and is joined. Recovery-lock acquisition and proof wait for all provider-inherited
  and parent-owned profile-lock descriptors to be gone. A recovery fence cannot release any local
  lease, Task/owner lock, or unjoined task.
- The race tests listed in the P2b-2 delivery card are required for future implementation
  acceptance and were not run for this docs-only contract acceptance. No source behavior or tests
  changed. Documentation structural, ASCII, diff, link and status checks passed.
- Startup remains `FIXED_FAKE_V1`; Product/Codex wiring and M2-P2 composition remain open, while
  M2-S1/S2 admission and live provider authority gates remain closed. See the
  [P2b-2 mediation contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
  [P2 delivery map](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  and [README status](../README.md).

## 166. M2-P2b-2a external AppServer session boundary implemented and accepted offline (2026-11-07)

- Added an external stream-only protocol-session entry point through
  `AppServerClient.from_streams()` and `ExternalAppServerClient`. `AppServerStdin` exposes only
  write/drain and `AppServerReader` only read/readline. The session receives no `LaunchSpec`,
  `ScopeLaunch`, `ProfileLock`, `asyncio.subprocess.Process`, raw transport/fd, or process-control
  API. It performs the normal initialize handshake over supplied streams. Supervisor-driven
  close/fatal protocol failure drains session-owned protocol work and drops wrappers without
  closing physical parent-owned endpoints; it returns no termination report and makes no
  containment claim.
  A handler can initiate close without waiting on itself; a later external close joins that
  handler, and cancellation is deferred across teardown and the join.
- Owned-mode `AppServerClient` remains the default and retains its existing spawn, handshake,
  process-group/scope teardown, and `TerminationReport` behavior. The new external session remains
  separate from that process owner.
- Focused command `uv run --locked pytest -q tests/unit/test_codex_app_server_client.py` passed 68
  tests. Coverage includes external handshake/calls, unavailable spawn/control APIs, protocol
  failure/cancellation, ordinary fake-server survival after session close, handler-initiated close,
  and supervisor close joining that handler even when caller cancellation arrives during delayed
  teardown. Scoped checks passed:
  `uv run --locked ruff check src/agent_harness/providers/codex/client.py tests/unit/test_codex_app_server_client.py`,
  `uv run --locked ruff format --check src/agent_harness/providers/codex/client.py tests/unit/test_codex_app_server_client.py`,
  and `uv run --locked mypy src/agent_harness/providers/codex/client.py tests/unit/test_codex_app_server_client.py`.
  Diff and ASCII checks passed. The full suite was not run.
- Independent Sol review approved the final slice on 2026-11-07. Source commits:
  `d1113d9`, `6d277db`, `26a2a40`, and `c230bd6`.
- This slice does not implement the parent Process supervisor or adapter-side session close/join
  before parent cleanup, ProductRunner admission pumping, adapter process-lifecycle split,
  Task/quota/STOP/recovery wiring, or Codex startup selection. The accepted P2b-2 coordinator
  remains open; startup stays `FIXED_FAKE_V1`, and M2-S1/S2 and live gates remain closed. See the
  [accepted P2b-2 contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
  [M2 delivery map](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [Codex client contract](CODEX_APP_SERVER_CLIENT.md), and [README](../README.md).

## 167. M2-P2b-2 protocol-task ownership clarification accepted offline (2026-11-07)

- Clarified layered task ownership after P2b-2a. `ExternalAppServerClient` owns and joins its
  private reader, stderr and server-request tasks through `close()`. The adapter must await
  `close()` from outside the protocol task group before sending a typed finish/abort request; a
  later close joins a handler that initiated close. The parent supervisor owns the process,
  physical stream endpoints, watcher, admission, abort, stop, teardown and exact-unit cleanup tasks.
- Terminal cleanup reply still requires joined protocol tasks, joined parent work, exact scope
  emptiness and the accepted profile-lock descriptor order. A blocked session close keeps the
  operation unresolved and prevents proof, Task/Run writes and lease release. It grants no process,
  Codex startup, provider, account, model, paid, or live-action authority.
- This is a protocol clarification only. The parent supervisor, adapter close/join integration,
  ProductRunner admission pump, and Task/quota/STOP/recovery wiring remain unimplemented. Startup
  remains `FIXED_FAKE_V1` and M2-S1/S2 and live gates remain closed.
- Independent Sol review approved the clarification on 2026-11-07. Documentation structure,
  consistency, ASCII and diff checks passed. No application tests were run. See [P2b-2 contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-p2b-2-protocol-task-ownership-clarification),
  [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [Codex client boundary](CODEX_APP_SERVER_CLIENT.md), and [README status](../README.md).

## 168. M2-P2b-2b exact OBSERVED append and readback implemented and accepted offline (2026-11-07)

- Updated standalone `journaled_spawn_scoped` to compare the complete `OBSERVED` append
  acknowledgement and durable record readback against the expected event, including process-use
  ID, sequence, kind, payload bytes, SHA-256 digest, and requested `recorded_at`. It verifies the
  exact retained intent/digest and one-event history before returning the process.
- A missing, divergent, malformed or failed readback follows the unresolved post-spawn cleanup
  path, returns no process and does not retry. Fifteen corruption cases cover append acknowledgement
  and readback fields, timestamps, missing records and read exceptions; each verifies one spawn and
  cleanup.
- Focused command `uv run --locked pytest -q tests/unit/test_codex_process_use_launch.py` passed 26
  tests. Scoped Ruff check/format, focused mypy for the two owned files, ASCII and `git diff --check`
  passed. Independent Sol review approved on 2026-11-07. The full suite was not run.
- This remains a standalone launcher change. ProductRunner mediation, parent process supervision,
  Task/quota wiring, STOP/recovery integration and Codex startup selection remain open; startup
  stays `FIXED_FAKE_V1`, and M2-S1/S2 and live gates remain closed. No systemd, provider, account,
  model or paid actions occurred. Source commits: `9381420`, `2e22b98`, and `91c9e21`. See [P2b-2
  delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
  and [README status](../README.md).

## 169. M2-P2b-2c acquisition-backed ProfileLock duplication implemented and accepted offline (2026-11-07)

- A successful `try_lock_profile` flock acquisition now creates a private witness bound to the
  exact open-file description and the pinned profiles-root, profile-directory and lock-file
  identities. Supervisor validation rechecks no-follow path identity, descriptor/OFD identity and
  performs a fresh nonblocking exclusive flock before and after duplication.
- `ProfileLockDuplicate` is a `ProfileLock` subtype accepted by `ScopeLaunch`; it retains an
  independent witness for the same OFD. A released, reused, retargeted or contended descriptor
  refuses duplication. If the host lacks `F_DUPFD_QUERY`, validation refuses and release keeps the
  lock/witness rather than closing a descriptor whose OFD identity is ambiguous. Callers must treat
  this as unresolved, not as completed release.
- The new isolated module `tests/unit/test_codex_profile_lock_capability.py` imports no
  `scope_support` and no systemd helper. `uv run --locked pytest -q
  tests/unit/test_codex_profile_lock_capability.py` passed 7 tests, covering held duplicate lifetime,
  explicit unlock plus competing OFD, raw/released/reused descriptors, changed path, unsupported
  query release, and `ScopeLaunch` compatibility. Scoped Ruff check/format, mypy for the source and
  isolated test file, ASCII and diff checks passed. Independent Sol review approved the code and
  the isolated tests. Source commits: `114bcd7`, `7fd1190`, and `1a8f63b`.
- Disclosure: an initial invocation of the legacy `tests/unit/test_codex_scope_launch.py` module
  accidentally triggered its import-time user-manager probe and real user-manager-marked tests; it
  reported 40 passing. That run is excluded from acceptance evidence. Its test cleanup paths ran,
  but no separate post-run user-manager state inspection was performed. The new capability tests
  were moved to the isolated module, and no further systemd commands were run for this slice.
- ProductRunner mediation, the parent Process supervisor, Task/quota wiring, STOP/recovery
  integration and Codex startup selection remain open. Startup remains `FIXED_FAKE_V1`; M2-S1/S2
  and live gates remain closed. No live provider, account, model or paid action occurred. See
  [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-active-generation-process-use-gate),
  and [README status](../README.md).

## 170. M2-P2b-2d typed owner process-use request boundary implemented and accepted offline (2026-11-07)

- Added immutable typed values for Task and quota process-use launch requests, placement replies,
  child finish/abort requests, and parent terminal results. The parent terminal result is
  RESOLVED-only; uncertain cleanup is owner-internal and sends no child-facing terminal reply. Task
  requests bind the complete
  `ProviderInvocationKey`, its matching Attempt ID and a plan digest; quota requests bind a distinct
  observation ID. Both bind Runtime/generation, capsule, provider/profile/settings pins, launch
  argv/environment/cwd and metadata-only profile-lock identity. Product generation values use a
  canonical positive decimal string.
- Environment values are snapshotted into immutable pairs and malformed or duplicate keys fail
  validation. Placement requires exact `AppServerStreams`, `AppServerStdin`, and `AppServerReader`
  types. Terminal replies are distinct from child requests and do not assert scope emptiness.
- Focused command `uv run --locked pytest -q tests/unit/test_product_process_use_requests.py`
  passed 25 tests. Scoped Ruff check/format, mypy for the source and isolated test file,
  `git diff --check`, and ASCII checks passed. Independent Sol review approved after three validation
  findings were repaired. The full suite was not run.
- This slice defines value and port types only. The parent request pump, process supervisor,
  ProductRunner/Codex wiring, Task/quota execution, STOP/recovery integration and startup selection
  remain open. Startup stays `FIXED_FAKE_V1`; M2-S1/S2 and live gates remain closed. No systemd,
  provider, account, model or paid operation occurred. Source commits: `1d0c419` and `c90d8a7`.
  See the [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [accepted P2b-2 contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
  and [README status](../README.md).

## 171. M2-P2b-2e owner profile-lock capability bridge implemented and accepted offline (2026-11-07)

- Extended `OwnerProcessUsePort.request_launch` with a separate keyword-only borrowed
  `lock_source: ProfileLock` capability. The Task/quota request values remain immutable data and do
  not carry a lock object or fd.
- Added `duplicate_process_use_profile_lock`, which checks the request Runtime/generation/capsule
  pins against the expected `RecoveryCapsuleV2`, verifies the selected profile and request metadata
  against capsule physical identity, validates the source acquisition witness/active flock and OFD,
  and repeats capsule/source path/duplicate identity checks after duplication. It returns only the
  parent-owned `ProfileLockDuplicate`. The child's original is never released by this bridge.
- If recheck fails after duplication and release cannot be proven complete, the helper raises a
  cleanup error carrying the still-held duplicate, so the caller cannot silently treat descriptor
  cleanup as complete.
- Focused command `uv run --locked pytest -q tests/unit/test_product_process_use_lock.py` passed 14
  isolated tests using disposable local profile files and flock. Coverage includes mismatched
  request/capsule/runtime/generation/profile/lock metadata, uncredentialed source refusal, lost
  active flock, replaced lock path/fd, unsupported OFD identity, duplicate lifetime and exception
  cleanup. Scoped Ruff check/format, mypy for owned files, `git diff --check`, and ASCII checks
  passed. Independent Sol review approved. The full suite was not run.
- This bridge does not retain the child's original lock through cancellation and terminal reply, run
  a request pump, supervise a Process/scope, append journal records, or wire ProductRunner/Codex.
  Full Task/quota/STOP/recovery lifecycle remains open. Startup stays `FIXED_FAKE_V1`; M2-S1/S2 and
  live gates remain closed. No systemd, provider, account, model, paid, or external actions occurred.
  Source commit: `627eead`. See the [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [accepted lock-source clarification](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract),
  and [README status](../README.md).

## 172. M2-P2b-2f exact external session-join receipt implemented and accepted offline (2026-11-08)

- `ExternalAppServerClient` claims one exact `AppServerStreams` instance and returns an opaque
  `ExternalAppServerJoinReceipt` only after its protocol tasks and any handler-initiated close have
  joined. A receipt for a copied/replaced stream container or another session does not match. The
  base `AppServerClient` constructor rejects the externally managed streams path, preventing a
  second protocol task group from bypassing the claim. The owner resolution port requires the
  receipt as a keyword-only argument.
- Focused command `uv run --locked pytest -q tests/unit/test_codex_app_server_client.py
  tests/unit/test_product_process_use_requests.py` passed 94 tests, including exact stream
  identity, single-session claim, handler close, and cancellation-after-join behavior. Ruff lint and
  format, mypy for the two touched source modules, `git diff --check`, and ASCII checks passed. Full
  `uv run --locked mypy src tests` reports 24 errors, reproduced unchanged on `develop` baseline
  `f7ada62`. The full repository test suite was not run.
- This receipt proves only the session protocol task group joined; the owner must compare it with
  the exact placement streams. It does not prove process termination, scope emptiness, endpoint
  closure or descriptor ordering. Parent request pumping, process/scope supervision, ProductRunner
  and Codex wiring, Task/quota dispatch, STOP/recovery and startup selection remain open. Startup
  stays `FIXED_FAKE_V1`; M2-S1/S2 and live gates remain closed. Source commits: `ddbde2e` and
  `edb170e`. See the [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [receipt protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-exact-external-session-join-receipt),
  [Codex client contract](CODEX_APP_SERVER_CLIENT.md), and [README status](../README.md).

## 173. M2-P2b-2g parent-owned supervisor scaffold implemented and accepted offline (2026-11-08)

- Added `ProcessScopeSupervisor` to retain the journaled child `Process`, the parent-owned
  profile-lock duplicate, and the process watcher. Scope resolution runs in the captured owner task
  and requires the exact request and an opaque session-join receipt matching the retained stream
  container.
- Resolution defers caller cancellation while bounded stdin-close and process-watcher waits settle.
  Timeouts cancel and join owned waiters; uncertainty remains `UNRESOLVED` and does not release the
  profile-lock duplicate. A second request cannot change a settled resolution's identity.
- Focused command `uv run --locked pytest -q tests/unit/test_codex_process_supervisor.py
  tests/unit/test_codex_process_use_launch.py` passed 47 tests. Scoped Ruff lint/format, mypy for the
  two changed Python files, `git diff --check`, and ASCII scans passed. Independent review approved
  after two cancellation regressions were fixed. The full repository suite was not run.
- This is a fail-closed supervisor scaffold only. It returns `UNRESOLVED` because there is no active
  Product cleanup authority, exact-unit stop, fresh cgroup emptiness proof, or descriptor release
  path. No terminal Product reply, proof consumption, Task/Run write, or lease release is wired.
  ProductRunner request pumping, Task/quota dispatch, STOP/recovery integration, and Codex startup
  selection remain open. Startup stays `FIXED_FAKE_V1`; no live systemd, provider, account, model,
  paid, or external action occurred. Source commits: `a6daf9b`, `f6c8bb7`, `a744597`, `caecba0`,
  `7aa2949`, `a8fe53d`, `7e14c03`, and `42d92ca`. See the [P2b-2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child), [accepted coordinator contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract), and [README status](../README.md).

## 174. M2-P2b-2h owner-task process-use pump implemented and accepted offline (2026-11-08)

- Added `ProductProcessUseRequestPump`, a one-shot owner-task primitive that runs one tracked Task
  or quota child and services its typed launch/resolution requests through a bounded queue. It
  validates request and result identities, exact placement streams, and the matching external
  session-join receipt before a proven cleanup returns a RESOLVED-only process-use reply. Uncertain
  cleanup remains owner-internal, sends no child reply, and keeps the child and owner pending until
  cancellation or recovery.
- Cancellation retains one queue waiter, defers repeated owner cancellation while draining, routes
  a resolution already captured by the waiter even if the child also exits, and joins child/helper
  tasks. Uncertain scope resolution remains explicit. Exceptions from completed teardown tasks are
  observed without changing their stored result or suppressing owner cancellation.
- Focused command `uv run --locked pytest -q tests/unit/test_product_process_use_pump.py` passed 18
  tests. Scoped Ruff lint/format, mypy, `git diff --check`, and ASCII checks passed. Independent Sol
  review approved the cancellation and teardown paths. The full repository suite was not run.
- This is a standalone primitive only. It is not integrated into ProductRunner, ProductRuntime
  generation, Codex adapter/quota observer, the parent supervisor, Task/quota dispatch, or
  STOP/recovery. It does not grant active cleanup authority, stop a unit, prove cgroup emptiness,
  send Product Task/Run terminal replies, or release a task lock or generation lease. Startup remains
  `FIXED_FAKE_V1`; M2-S1/S2 and live gates remain closed. No live systemd, provider, account, model,
  paid, or external action occurred. Source commits: `8567d1f`, `09b622c`, `ce43f35`, `fb6f7c5`,
  `3fc0540`, and `569e66b`. See the [P2b-2h delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child),
  [accepted coordinator contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract),
  and [README status](../README.md).
  The resolved-only child reply correction is recorded in section 175.

## 175. M2-P2b terminal cleanup replies require resolved-only proof (2026-11-08)

- `ProcessUseTerminalReply` now accepts only `RESOLVED`. The resolution handler uses `None` as an
  internal no-reply outcome when cleanup remains uncertain. The pump marks itself unresolved and
  leaves the child's reply pending during normal operation. If cancellation drain encounters that
  no-reply result, the pump cancels and joins the child without sending a terminal acknowledgment.
  A future Product coordinator must retain its Task lock and generation lease until recovery permits
  release; this standalone pump owns no lease. Proven-empty cleanup replies `RESOLVED` independently
  of the provider Task's success, failure or cancellation result.
- Focused request and pump tests reject `UNRESOLVED` terminal construction, verify a pending child
  and owner after uncertain cleanup, exercise cancellation draining/joining, and preserve exact
  receipt and captured-resolution race coverage. The focused request/pump command passed 46 tests;
  Ruff lint/format, scoped mypy, `git diff --check`, and ASCII checks passed. No ProductRunner
  integration, live startup, provider operation, systemd action or scope proof is added by this
  contract correction. Source commits: `de85c5e` and `32b2cbb`.

## 176. M2-P2b-2i active-owner process cleanup authority design accepted offline (2026-11-08)

- The active-owner cleanup contract defines a distinct owner-task-bound guard for already admitted
  Task or quota process-use operations. It binds the current Product owner/process, generation lease,
  Task lock, `CODEX_PROCESS_BOUND_V1` basis, resource/provider/settings/capsule pins, exact operation,
  durable intent and `OBSERVED` unit identity. The recovery-only `RecoveryStopGuard` remains separate.
- `RUNNING` permits cleanup only for the exact admitted operation; `STOPPING` requires the exact
  pending STOP and its cancellation signal; active-owner `RECOVERY_REQUIRED` requires a verified
  same-owner transition and permits cleanup-only work. FINISH/ABORT and session-join receipts are
  prerequisites, not authority. Live cleanup never appends or consumes `PROVEN_EMPTY`.
- Exact-unit stop is revalidated against the durable observation and capsule-pinned manager anchor.
  Fresh exact-unit observations bracket a complete empty cgroup snapshot and follow the accepted
  observation transition matrix. Parent-owned cleanup helpers and lock descriptors must be joined
  and closed before `RESOLVED`; unresolved cleanup sends no terminal reply and retains the lease and
  locks. Provider outcome remains separate from cleanup completion.
- Sol independently approved the design after the draft was clarified to separate manager-anchor
  identity from OBSERVED unit fields, reject `ABSENT`-to-present and pruned-to-exact transitions, and
  require parent cleanup helpers to join before `RESOLVED`. Documentation structural, ASCII and
  `git diff --check` checks passed. No tests were needed or run for this documentation-only slice.
- Design acceptance only: no implementation authority, ProductRunner/Codex wiring, provider action,
  systemd operation, scope proof, or live gate is added. Startup remains `FIXED_FAKE_V1`; M2-P2
  composition and M2 exit remain open. See the [accepted contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2i-active-owner-process-cleanup-authority-contract)
  and [M2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child).

## 177. M2-P2b-2j scoped Product Task-lock capability implemented and accepted offline (2026-11-08)

- `ProductRunner._lock()` now yields an opaque capability only while its existing Project/Task
  flock is held. It exposes a copied `TaskKey` and a revalidation method, checks the current
  exclusive flock through a retained duplicate witness for the captured lock file, validates
  witness/path device/inode identity, and expires on context exit. `_lock()` closes the original
  numeric descriptor before yielding, preventing descriptor reuse from retargeting validation or
  release. It registers the instance with its private active capability state; direct construction
  and unregistered instances are refused. The fd is not exposed through the capability API.
- Focused ProductRunner tests cover successful scoped use, wrong Task, foreign-task use, use after
  release, lock-path replacement, direct-construction refusal, and a lost flock with a competing
  holder, plus reuse of the closed original descriptor number. `uv run --locked pytest -q tests/unit/test_product_runner.py`
  passed 71 tests. Scoped Ruff lint/format and mypy,
  `git diff --check`, and ASCII checks passed; the full repository suite was not run.
- Independent Sol review approved after verifying that direct and unregistered construction fail,
  the retained duplicate witness detects a competing flock holder, and reuse of the original
  descriptor number cannot retarget validation or cleanup. Sol reran all 71 focused tests plus Ruff
  and diff checks; no blocking findings remain. Commits: `d8288fa`, `7f3ebdb`, and `23b1dad`.
- This capability grants no process stop, cleanup, recovery, or provider authority. No Codex,
  systemd, process-use dispatch, active-cleanup guard, or startup selection is wired; Product startup
  remains `FIXED_FAKE_V1`. M2-P2b-2i active cleanup guard issuance and Product/Codex wiring remain
  open.

## 178. M2-P2b-2k generation lease and Task lock co-held implemented and accepted offline (2026-11-08)

- Based on develop baseline `5b592f5`, each `ProductRuntimeGeneration` creates one
  `ProductProcessUseGate` bound to its generation and shares it with every ProductRunner binding.
  Product startup remains `FIXED_FAKE_V1`.
- Runnable `run` calls and due quota-wait visits acquire the gate lease while holding the exact
  Task-lock capability in the same asyncio task. The runner revalidates the Task lock before and
  after lease acquisition and keeps both through its bounded visit and awaited local work. Lease
  release occurs in that same task after the visit settles. If admission is closed, the runner
  returns `DISPATCH_FENCED` with a read-only current Task state and performs no Task/Run write or
  fake dispatch.
- STOP closes gate admission inside the `GenerationDispatchHandoff.stop` commit callback, after
  exact pending STOP and RUNNING owner validation and before durable `BEGIN_STOP`; control identity
  is revalidated after the awaited close and before apply. A pre-admitted fake visit may drain, while
  later visits are refused. Invalid STOP identity does not close gate admission. Recovery and
  owner-state uncertainty fences close new lease admission while leaving an active lease to drain.
- `ProductRunner.recover()` and `ProductRunner.reconcile_attempt()` remain outside this lease. Their
  RUNNING process-bound proof/recovery paths need a separate active-owner recovery slice that
  acquires under the Task lock while admission is open and refuses queued entry after closure; the
  gate cannot issue a new lease after `RECOVERY_REQUIRED`.
- Focused tests cover shared generation binding, Task-lock/lease task co-ownership, foreign-task
  release refusal, blocking fake visit retention, quota-wait visit retention, STOP close/drain and
  subsequent no-write/no-dispatch fencing, invalid STOP preservation, and recovery admission
  closure. The combined focused command passed 216 tests:

  ```sh
  uv run --locked pytest -q tests/unit/test_product_process_use_gate.py tests/unit/test_product_runner.py tests/unit/test_product_runtime_resource_factory.py
  ```

- Scoped Ruff, format and mypy passed with the same seven owned source/test paths:

  ```sh
  uv run --locked ruff check src/agent_harness/core/product_runner.py src/agent_harness/core/product_runner_types.py src/agent_harness/runtime/product_process_use_gate.py src/agent_harness/runtime/product_generation.py tests/unit/test_product_runner.py tests/unit/test_product_process_use_gate.py tests/unit/test_product_runtime_resource_factory.py
  uv run --locked ruff format --check src/agent_harness/core/product_runner.py src/agent_harness/core/product_runner_types.py src/agent_harness/runtime/product_process_use_gate.py src/agent_harness/runtime/product_generation.py tests/unit/test_product_runner.py tests/unit/test_product_process_use_gate.py tests/unit/test_product_runtime_resource_factory.py
  uv run --locked mypy src/agent_harness/core/product_runner.py src/agent_harness/core/product_runner_types.py src/agent_harness/runtime/product_process_use_gate.py src/agent_harness/runtime/product_generation.py tests/unit/test_product_runner.py tests/unit/test_product_process_use_gate.py tests/unit/test_product_runtime_resource_factory.py
  ```

- `git diff --check` and ASCII checks passed; the full repository suite was not run. At this
  slice's baseline, full repository mypy reported 24 `AppServerClient` generic-annotation errors in
  8 files, reproduced on baseline `5b592f5`; [section 179](#179-m2-full-repository-mypy-restored-after-appserverclient-annotation-fix-2026-11-08)
  records their type-only correction.
- This is offline fake-only visit coordination. It adds no Codex, systemd, provider, model, account,
  paid, active cleanup, process-stop, or empty-scope authority. Sol independently approved the slice
  with no blockers, confirming lease/Task-lock co-ownership, STOP closure, recovery admission fences,
  and the explicitly excluded `recover()`/`reconcile_attempt()` paths.

## 179. M2 full repository mypy restored after AppServerClient annotation fix (2026-11-08)

- Develop baseline `8b98a1d` had 24 full-repository mypy errors in 8 files, all caused by missing
  generic close-result arguments or local annotations for the direct `AppServerClient` type. The
  same errors were reproduced on the preexisting `5b592f5` baseline. The follow-up annotates direct
  clients with their exact `TerminationReport` close result in the adapter, quota reader and related
  test/live helpers. External-session client results remain distinct. No runtime behavior changed.
- Source commit: `b042d56`. `uv run --locked mypy src tests` passed with 267 source files.
- `uv run --locked ruff check .` and `uv run --locked ruff format --check .` passed; 389 files were
  already formatted. The focused fake-server suites passed 364 tests:

  ```sh
  uv run --locked pytest -q tests/unit/test_codex_app_server_client.py tests/unit/test_codex_adapter.py tests/unit/test_codex_quota.py
  ```

- `git diff --check` passed. The full repository pytest suite was not run. No live provider, account,
  model, systemd or paid action occurred. This restores the repository mypy check and does not close
  M2 or change the fake-only Product startup selection.

## 180. M2-S1 live-admission evidence inventory recorded (2026-11-08)

- Based on `develop` baseline `b693e8a`, this docs-only entry links the
  [M2-S1 evidence inventory](M2_LIVE_ADMISSION.md) and corrects the stale
  [Codex profile-home note](CODEX_PROFILE_HOME.md) about config-layer validation: current
  `adapter.py` validates the account after `initialize`, then calls the config-layer validator
  before quota/thread setup.
- The inventory separates offline source/test evidence from the historical 2026-11-04 live
  record. The old run used the earlier adapter/configuration path, consumed its ten-thread
  allowance, and recorded `/tmp` write bypass and bundled skills in the model context. Current
  hardened sandbox flags, Developer-mediated control, authentication provisioning, billing and
  in-turn guard behavior are not established by that record.
- This is evidence organization only. It does not close M2-S1 or M2-S2, authorize live actions,
  claim current-path safety, activate Developer, or select Codex for Product startup. Product
  startup remains `FIXED_FAKE_V1`.
- The only user-owned decisions recorded here are paid-use scope and bounded authorization for a
  new live check. The earlier ten-thread authorization is exhausted.
- Verification: documentation link/structure, ASCII and `git diff --check` checks only. No tests,
  provider/model/account actions, or live probes were run.

## 181. M2-P2b-2l Product recovery gated by generation lease implemented and accepted offline (2026-11-08)

- Implemented on `develop` baseline `e03fc35` by source commits `1e0770d` and `d9eed8d`.
  Independent Sol review approved on 2026-11-08 with no blockers. ProductRunner `recover()` and
  `reconcile_attempt()` now
  acquire the same generation lease while holding the exact task-affine Task-lock capability.
  The lock is revalidated after waiting. The lease is propagated to process-bound recovery reached
  from `run`, due quota visits, explicit recovery, and reconciliation.
- For typed process-boundary proof, the resolver runs outside short admission. Under admission,
  the runner re-reads the exact invocation and journal facts, validates the resolved proof against
  current facts, and completes dependent writes while retaining the Task lock and lease. STOP that
  closes first causes proof discard and no dependent writes; an already admitted proof consumption
  completes before STOP's admission close returns. A queued closed recovery returns `RECOVERING`;
  explicit reconcile raises `RunnerBlocked` without boundary invocation or writes. No-gate
  standalone ProductRunner behavior remains compatible.
- Cancellation during an admitted proof-dependent phase is deferred in the owning asyncio task.
  Shielded store/workspace offloads drain, sequential writes finish under the Task lock, lease and
  admission, and then the caller observes cancellation. An operation failure is surfaced instead
  of being hidden by cancellation.
- Focused command passed 168 tests:

  ```sh
  uv run --locked pytest -q tests/unit/test_product_runner_recovery.py tests/unit/test_product_runner.py
  ```

- Scoped Ruff lint, format and mypy passed for `src/agent_harness/core/product_runner.py`,
  `tests/unit/test_product_runner.py`, and `tests/unit/test_product_runner_recovery.py`.
  `git diff --check` and ASCII checks passed for the implementation. Documentation structure/link,
  ASCII and `git diff --check` checks passed for this acceptance record.
- This does not implement the active-owner cleanup guard, exact stop, scope emptiness, Codex
  Product wiring, or startup selection. Startup remains `FIXED_FAKE_V1`; M2-S1/S2 and live gates
  remain closed.

## 182. M2-P2b-2m owner-held active-operation binding design accepted offline (2026-11-08)

- Based on `develop` baseline `5fcd435`, this documentation-only change clarifies the accepted 2i
  active-owner cleanup contract. Two independent Sol design reviews approved the initial proposal
  and its clarification delta on 2026-11-08, both with no blockers. The review scope was the
  documentation contract only; no code or live action was reviewed or authorized.
- The clarified design requires the Product generation coordinator to create an owner-held
  operation binding inside the exact ProductRunner task that holds the generation lifetime lease
  and Task-lock capability. Binding creation, intent/readback, bounded launcher placement/join,
  exact-unit observation and verified `OBSERVED` append/readback occur inside `lease.admission()`;
  admission ends after verified `OBSERVED`, while the binding, lease and Task lock remain with the
  owner task through provider operation and cleanup resolution.
- A Task binding includes the complete `ProviderInvocationKey`, Attempt and plan digest. Its
  invocation Project/Task must equal both the enclosing `TaskKey` and Task-lock capability's
  `TaskKey`. A quota binding records its exact observation ID against the enclosing visit's
  `TaskKey`; the child request schema need not change, cross-Task substitution is refused, and
  quota evidence cannot satisfy Task proof. The binding retains owner/generation/basis/resource/
  provider/settings/capsule pins, launch and supervisor association, intent/digest, exact OBSERVED
  record, placement/result and restricted-stream identities, join state, phase, and descriptor
  lifecycle. Pump messages and callbacks remain routing evidence and cannot recreate authority.
- The capsule-pinned manager-anchor identity is a pin, not stop authority or an OBSERVED unit field.
  Cleanup must acquire a live capsule-pinned `PinnedManagerAnchor` with the exact-unit stop
  capability, match it separately to the retained identity, and hold it through stop and
  revalidation; a closed prelaunch anchor cannot be reused. If cleanup is unresolved, the owner
  operation cannot unwind through the current lease-release `finally` or Task-lock context exit.
  It remains fenced and retains the lease, Task/owner locks, descriptors and unjoined work until
  cleanup resolves or the owner process dies into prior-owner recovery.
- The implementation sequence described by this design has advanced: the owner-held ProductRunner
  coordinator (2n) and active guard/exact-stop seam (2o) are independently accepted offline.
  The next slice is 2p: exact-unit and cgroup empty proof, supervisor reply/descriptor ordering,
  and Task/quota/STOP/recovery composition. It depends on 2n/2o and the accepted supervisor/pump
  primitives, with focused failure tests and independent review.
- At the time of this design-contract acceptance, no code changed and no tests were run. Its
  documentation fence/local-link validation, ASCII checks and `git diff --check` passed. The
  implementation status has since advanced as recorded below: 2n and 2o are accepted offline;
  2p still covers empty-boundary proof and supervisor/reply integration. The implementation tasks
  proceed separately under the approved sequence, with focused failure tests and independent
  review.
  Startup remains `FIXED_FAKE_V1`; systemd, Codex/Product dispatch, provider, model, account, paid
  and live gates remain closed.

## 183. M2-P2b-2n ProductRunner owner-operation coordinator accepted offline (2026-11-08)

- Based on `develop` baseline `1c46fc1`. ProductRunner Task invocation and due quota observer
  paths now run through an owner-operation coordinator when one is explicitly configured. The
  exact owner Task holds its Task-lock capability and generation lease while the coordinator
  binds the TaskKey, Task invocation/Attempt/plan or quota observation ID, launch evidence and
  cleanup lifecycle. Task and quota identities remain distinct; quota observation IDs are bound
  to their enclosing TaskKey before the observer starts.
- The child receives a request-only facade. The owner validates typed launch placement, supervisor
  association, process-use intent, exact `OBSERVED` journal evidence, capsule pins, and retained
  manager-anchor identity within `lease.admission()`. Admission ends after verified `OBSERVED`;
  the owner-held binding, lease and Task lock remain through operation and cleanup resolution.
  The retained pump keeps unresolved cleanup pending in the same owner task and services its exact
  cancellation ABORT; it does not synthesize a terminal reply or empty-scope proof.
- The pump child runs under a fresh context and receives a queue-only channel; owner binding, lease
  and Task-lock state are not copied into the child. Runtime/generation/capsule/provider/profile/
  settings and actual held profile-lock identity are validated inside admission before the launch
  callback. Closed admission and pre-handler cancellation refuse without dispatch; pre-handler
  cancellation propagates as `CancelledError` after child/helper drain.
- A coordinator-configured quota observer missing either owner-port argument fails closed before
  invocation. ProductRuntimeGeneration validates the current owner/resources and supplies no
  Codex coordinator for `FIXED_FAKE_V1`. Offline tests explicitly inject a fake coordinator to
  exercise actual ProductRunner Task and quota callsites; the generation startup test asserts
  fixed-fake runners hold no coordinator.
- Verification: 246 focused tests passed across owner-operation, request-pump, ProductRunner and
  Product runtime resource-factory tests. The failure matrix includes wrong owner, wrong or expired
  Task lock, wrong-generation lease, Task/quota substitution, incompatible quota observer, seven
  mismatched launch-pin refusal cases, closed admission, and pre-handler owner cancellation,
  unresolved launch before placement with retained Runner lock/lease observed in a disposable
  process, and lease-before-Task-lock release. Pump tests cover child early exit/failure after
  placement, unresolved reply, and cancellation draining. Scoped Ruff check, Ruff format check and
  mypy passed for the eight changed Python files. Diff, ASCII and relative-link checks passed.
  Independent Sol review approved with no blocking findings on 2026-11-08.
- Active cleanup guard and active-only exact stop are implemented as an isolated offline seam in
  2o. No cgroup empty-scope proof, descriptor release, complete Task/quota/STOP/recovery
  composition, live systemd, Codex startup selection, provider/model/account/paid use, or
  M2-S1/S2/live admission is implemented or enabled. Startup remains `FIXED_FAKE_V1`.

## 184. M2-P2b-2o active cleanup guard and exact stop implemented and accepted offline (2026-11-08)

- Based on `develop` baseline `8769c41`. A private active cleanup guard is issued only by the
  Product owner coordinator from its retained binding after the exact resolution request and
  external-session join receipt match the retained placement streams. The guard is not exposed to
  the child and its issuer is private.
- The coordinator requires a concrete private generation-owned verifier, not a caller-supplied
  phase enum or callback. It re-reads the held owner lock/process, durable owner/control head,
  resource/provider/settings/capsule pins, and exact current process-use intent/OBSERVED record.
  RUNNING authorizes only the bound operation. STOPPING requires the locally verified exact pending
  STOP command and cancellation signal; RECOVERY_REQUIRED requires the verified generation
  transition, current owner/process and closed admission. Source errors fail closed.
- The active-only stop path obtains its own capsule-pinned `PinnedManagerAnchor`, matches it to the
  retained manager-anchor identity, and checks the exact OBSERVED unit name, description, slice,
  InvocationID and ControlGroup. After awaited manager validation it synchronously rechecks the
  held profile lock, lease/Task lock, phase, pins and journal immediately before the exact stop.
  It repeats validation after the stop callback, including ambiguous errors. A stop attempt is
  one-shot; uncertain results retain the binding, lifetime lease, locks and pinned manager anchor.
  `RecoveryStopGuard` and `request_stop_exact_unit` remain recovery-only.
- A source-backed resolution callback cannot deliver terminal `RESOLVED` without the later 2p
  scope proof. This slice adds no cgroup emptiness proof, descriptor release, complete Task/quota/
  STOP/recovery composition, process-bound START selection, live systemd/provider/account/model/
  paid behavior, or M2-S1/S2/live admission. ProductRuntimeGeneration remains `FIXED_FAKE_V1` and
  supplies no Codex coordinator; offline tests construct the concrete verifier against disposable
  SQLite control/journal data.
- Verification: the combined focused owner-operation, stopper and Product resource-factory suite
  passed 162 tests before the final targeted regressions. The final verifier/guard/stop regression
  set passed 4 tests in 1.83s. Scoped Ruff check, Ruff format and mypy passed for five Python files;
  `git diff --check` and ASCII checks passed. Sol approved the race corrections with no remaining
  blocker on 2026-11-08. The full repository suite was not run. See the [2o delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2o-issue-the-active-cleanup-guard-and-exact-unit-stop) and [README status](../README.md).

## 185. M2-P2b-2p exact scope empty proof and terminal resolution accepted offline (2026-11-08)

- Based on `develop` baseline `67deee5`. The owner coordinator uses the exact retained placement,
  OBSERVED journal identity and joined AppServer session. It resolves the supervisor, requests an
  exact-unit stop when needed, joins the retained process wait, and proves the exact scope empty
  with two exact-unit observations bracketing one complete cgroup subtree snapshot under a
  revalidated manager anchor.
- A private owner proof and one-use release ticket gate output settlement and profile-lock
  duplicate release. The supervisor drains each parent-owned stdout/stderr reader to EOF, closes
  its transport, and joins both output finalizers plus the retained Process.wait task under the
  configured bound. Before releasing either the supervisor duplicate or manager anchor, the owner
  revalidates the Task lock, generation lease, phase, journal evidence, profile lock and manager
  anchor after output finalization. Failure, timeout, cancellation or phase change withholds the
  terminal reply and retains unresolved ownership and descriptors.
- Verification: the focused supervisor, owner-operation and Product resource-factory suite passed
  184 tests. The exact independent review order passed 87 tests. Scoped Ruff check, Ruff format
  check and mypy passed for the eight changed Python files. `git diff --check` and ASCII checks
  passed. Independent Sol review approved with no blocking findings on 2026-11-08. The full
  repository suite was not run.
- This is accepted offline only. ProductRuntimeGeneration remains `FIXED_FAKE_V1`; no process-bound
  START selection, P3 installed-child recovery acceptance, live systemd/provider, account, model or
  paid operation is enabled. M2 remains open. See the [2p delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2p-prove-exact-scope-emptiness-and-compose-terminal-resolution) and [README status](../README.md).

## 186. M2-P3a abandoned-owner relaunch and installed-wheel smoke accepted offline (2026-11-08)

- Based on `aa5e791`. The fixed-fake parent controller now uses a fresh `ProductRuntimeProcessInspection`
  before child launch. Eligibility binds the exact pending START, Runtime head and retained owner;
  requires process ABSENT or DIFFERENT_IDENTITY and owner lock AVAILABLE; and rejects MATCH,
  UNKNOWN, CONTENDED or UNKNOWN lock observations. Prior START/STOP references remain durable for
  child recovery. After launch, the child remains authoritative: it acquires the owner lock,
  revalidates pins and journal facts, runs the existing abandoned-generation recovery, and then
  claims the fresh generation. No process-bound START selection was added.
- Tests cover abandoned-owner eligibility with old STOP and interrupted START references,
  completed recovery-only FAILED retry, same-PID/different-start-time identity, refusal for
  MATCH/UNKNOWN/uncertain lock, and expired START. The full command
  `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py` passed 9
  tests, including the external-wheel smoke. The existing controller/startup selection
  `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py -k 'process_controller or startup_recovers_abandoned_owner or startup_keeps_start_pending or completed_recovery_marker'` passed 32 tests.
- The serial installed-wheel command
  `uv run --locked pytest -s -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_controller_recovers_killed_fixed_fake_child`
  passed. It built the wheel and installed it in a clean external Python 3.13.12 environment;
  import origin was external `site-packages`, outside the checkout. The smoke used the public
  controller path to start generation 1, killed its exact tracked child handle, then recovered and
  claimed generation 2. Durable owner history included STARTING, RUNNING, RECOVERY_REQUIRED and
  FAILED for generation 1. The already completed generation-1 START remains SUCCEEDED and
  acknowledged by that owner; the new START is SUCCEEDED and acknowledged by generation 2. A Task
  and Run were seeded through Product APIs
  before launch; their IDs and RUNNING states remained stable, the workspace path and Git-directory
  identity remained stable, and this fake-only fixture produced zero Steps, Attempts or provider
  invocations.
- Independent review approved the bounded relaunch/claim gate after verifying the recovery tests,
  including the external-wheel smoke, plus Ruff, mypy and diff checks. At this P3a baseline,
  `recovery_only=true` with a `RECOVERY_REQUIRED` owner was refused. The narrow fixed-fake partial-
  proof retry is separately implemented and accepted in section 188; the rest of full P3 remains
  open.
- This is accepted offline for P3a only. It does not establish process-tree
  containment, live behavior or full P3 acceptance. The full P3 crash matrix, cancellation and
  broader STOP/drain requirements, unknown-effect parking and UNVERIFIED host handling remain
  open; see the separately accepted partial-proof retry in section 188 and bounded Task-closure
  STOP/drain probe in section 200.
  Startup remains FIXED_FAKE_V1. Codex, systemd, provider, account, model, paid and M3 behavior are
  excluded. See the [P3a delivery card](M2_DELIVERY_PLAN.md#m2-p3a-relaunch-after-fresh-abandoned-owner-inspection) and [README status](../README.md).
## 187. M2-S1a Codex auth-file metadata preflight accepted offline (2026-11-08)

- The profile-home integrity check now inspects a present `auth.json` through an open directory
  chain with no-follow opens and verifies the opened root, profile and Codex directories remain
  bound to their current paths before accepting either presence or absence. It requires a regular
  file owned by the Harness user, readable by
  that user, without group/other access, execute or special mode bits, or hard links. It records
  only device/inode/owner/mode/link/size/timestamp metadata; it never reads bytes or computes a
  content hash. The launch spec retains that identity and adapter and quota paths recheck it under
  the profile lock immediately before process startup.
- Unsafe metadata, symlinks, hardlinks, wrong type, and file appearance/replacement after preflight
  are refused without creating a child. A missing file produces no identity, not an authenticated
  or eligible state. The check cannot prevent a same-user file change after the final preflight.
- Verification: profile-home 75 tests, adapter 183 tests and quota 114 tests passed (372 total).
  Full mypy passed on 269 source files; full Ruff lint/format and `git diff --check` passed. No live
  provider, authentication, account or model action was performed.
- Independent review approved this S1a slice after rerunning all 75 profile-home tests and refusing
  root, profile and Codex directory replacement probes with auth both present and absent. It does
  not implement credential provisioning, a durable eligibility lifecycle, or per-use Task/quota
  eligibility gates. M2-S1
  and live admission remain open. See the [S1a delivery card](M2_DELIVERY_PLAN.md#m2-s1a-check-codex-auth-file-metadata-at-launch-preflight) and [README status](../README.md).

## 188. M2-P3b partial-proof restart accepted offline (2026-11-08)

- Implementation based on the P3a fixed-fake controller boundary. Parent eligibility now
  permits a retry only for a pending START with matching Runtime head/generation, an exact retained
  owner whose state is RECOVERY_REQUIRED under recovery_only, process ABSENT or DIFFERENT_IDENTITY,
  AVAILABLE owner lock, and valid prior START/STOP references. MATCH, UNKNOWN, CONTENDED, UNKNOWN
  lock and mismatched references remain refused. The parent does not mutate old owner or Task facts.
- Controller evidence: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k recovery_only_partial` passed 7 tests
  on the final run. Coverage includes positive prior START and STOP references plus process, lock
  and history-refusal cases.
- Installed-wheel acceptance fixture: a disposable external Python 3.13.12 environment runs only
  the installed wheel with fixed fake provider evidence. It creates one DISPATCHED Attempt and 128
  later pending Tasks, with a malformed receipt on page 2. The first failed recovery reconciles the
  Attempt in page 1 before page 2 fails. A second launch preserves the exact pending START and
  RECOVERY_REQUIRED owner and leaves Task, Run and workspace unchanged. After receipt repair, a
  fresh child reruns the full scan, resumes the proof idempotently, seals generation 1 FAILED only
  after success, and claims generation 2.
- Verification: `uv run --locked pytest -q --tb=short
  tests/unit/test_product_process_controller_recovery.py` passed 16 tests, including the installed
  external-wheel partial-proof retry. `uv run --locked ruff check .`,
  `uv run --locked ruff format --check .`, `uv run --locked mypy src tests`, and `git diff --check`
  passed. No live provider, model, account or external service was used. Independent review
  approved the slice with no blocking findings after reproducing the 16-test recovery module and
  checking the full diff against the accepted P3a baseline. A follow-up history assertion confirms
  the partial Attempt has a durable UNKNOWN revision; its current head is FAILED after automatic
  RUNNER reconciliation. See section 201.
- Full P3 remains open: the complete crash matrix, process-tree containment, cancellation and
  broader STOP/drain requirements, unknown-effect parking and UNVERIFIED host handling are not
  established. The bounded Task-closure STOP/drain probe is separately accepted in section 200.
  Startup remains FIXED_FAKE_V1. Codex process-bound START, systemd, live providers/accounts/models,
  paid actions and M3 remain out of scope. See [P3b delivery card](M2_DELIVERY_PLAN.md#m2-p3b-retry-after-a-partial-recovery-proof), [README](../README.md), and the separate [M2-S1a auth preflight evidence](#187-m2-s1a-codex-auth-file-metadata-preflight-accepted-offline-2026-11-08).

## 189. M2-P2b-2q Task-side owner-mediated Codex adapter candidate (2026-11-08)

- Implementation commit `412e753c4a962c08bad1531293145a5b05ae74f3`, based on `develop` baseline
  `6b95efd`. `compose_codex_runner()` now passes the configured
  Product owner request port into each Codex adapter. The adapter requires a V2 capsule, retained
  provider-settings digest and process-use journal when that port exists; it checks the capsule's
  profile, project, executable, client and scope pins plus held profile-lock identity before
  requesting launch.
- The Task launch request binds the provider invocation, Attempt and exact
  `ProviderInvocationPlan` digest along with runtime/generation/capsule/settings pins and the
  prepared argv/environment/cwd. Owner mode uses only the returned restricted streams. Cleanup
  joins the external AppServer session before asking the owner to resolve; only an exact RESOLVED
  reply counts as parent-proven cleanup. Cancellation, timeout, ambiguity and unresolved outcomes
  request ABORT. Errors never fall back to owned process spawning or profile-only cleanup. The
  standalone adapter path remains unchanged when no owner port is supplied.
- Verification: `uv run --locked pytest -q tests/unit/test_codex_adapter.py
  tests/unit/test_codex_runner.py` passed 211 tests after the review correction in section 187.
  `uv run --locked ruff check .`,
  `uv run --locked ruff format --check .` (393 files), and `uv run --locked mypy src tests`
  (269 source files) passed. The full repository pytest suite was not run. The owner path test uses
  only the fake app-server and a fake process-stream owner; no systemd, provider account, network,
  model turn or paid action was used.
- This is a Task-side offline candidate only. ProductRuntimeGeneration wiring, normal Codex
  selection, quota mediation, wider P2 composition, P3 installed-child recovery, S1/S2 and live
  admission remain open. Startup remains `FIXED_FAKE_V1`; M2 remains open. See the [2q delivery
  card](M2_DELIVERY_PLAN.md#m2-p2b-2q-route-the-codex-task-adapter-through-owner-process-use-requests),
  [Codex adapter details](CODEX_ADAPTER.md) and [README status](../README.md).

## 190. M2-P2b-2q tracked-child and unresolved-lock correction (2026-11-08)

- Follow-up commit `7a84defa3452a6aca845f9b8150c4893b7484c04` corrects the Task adapter candidate
  from section 189. Both owner request calls now execute in the real ProductProcessUseRequestPump
  tracked child task; the launch path no longer uses the adapter's task-creating race helper, and
  resolution cleanup no longer runs in a shield helper task.
- The stop watcher cancels the tracked child only while an owner launch request is active. The
  adapter tracks whether launch entry occurred, treats only the pump's exact typed pre-handler
  refusal/cancellation as proven no-launch, and retains its profile-lock descriptor after an
  ambiguous entered launch or a missing/mismatched RESOLVED reply. In those states containment
  remains unproven. Cancellation during inline resolution also retains the lock.
- Verification: the focused Codex adapter/runner suite passed 211 tests, including the actual
  ProductProcessUseRequestPump channel for launch and resolution, pre-handler refusal, launch
  cancellation, failed reply lock retention and resolution cancellation. Locked Ruff check,
  format check (393 files), and mypy (269 source files) passed. Full repository pytest was not run.
- This correction adds no ProductRuntimeGeneration wiring, Codex startup selection, quota mediation,
  P3 installed-child recovery, S1/S2, credentials or live authority. Startup remains
  `FIXED_FAKE_V1`; wider P2 and M2 remain open.

## 191. M2-P2b-2q typed pre-handler cancellation delivery (2026-11-08)

- Follow-up commit `7662f03e3c950c37077aa233ee42f7aa45e45552` corrects the pump's cancellation
  handoff. When the owner launch callback raises the exact `ProductProcessUseRequestCancelled`
  sentinel before external handler entry, the pump now delivers that sentinel as the launch
  Future's exception. It does not convert the proof into an indistinguishable cancelled Future.
- The adapter recognizes only that exact typed proof as no-launch, reports a contained boundary
  refusal and releases its source lock after cleanup. Generic task cancellation remains ambiguous
  and retains the lock. The pump waits for child cleanup after the typed refusal, then propagates
  outer CancelledError so the original owner cancellation is preserved.
- Verification: the focused process-use pump, Codex adapter and runner suites passed 236 tests.
  The real parent-task cancellation regression confirms the child sees the typed proof and
  finishes cleanup before the pump propagates cancellation; the end-to-end adapter regression
  confirms contained classification and source-lock release. Generic and entered-launch
  cancellation retain the lock. Locked Ruff check, format check (393 files), and mypy (269 source
  files) passed. Full repository pytest was not run.
- No process authority or Product Runtime generation wiring was added. Normal Codex selection,
  quota mediation, wider P2, P3 installed-child recovery, S1/S2 and live gates remain open. Startup
  remains `FIXED_FAKE_V1`; M2 remains open.

## 192. M2-P2b-2q repeated-cancellation cleanup correction (2026-11-08)

- Follow-up correction on this branch preserves the exact `ProductProcessUseRequestCancelled`
  sentinel through adapter cleanup. The pump retains the typed launch's source lock, defers
  repeated parent cancellation while joining the tracked child, and propagates outer cancellation
  only after the child releases that lock. A child cleanup `RuntimeError` remains visible; a
  missing lock release is unresolved. No `BaseException` suppression or adapter-specific pump
  result marker is used.
- Verification: focused process-use pump, Codex adapter and runner suites passed 237 tests.
  Regressions cover a second parent cancellation while cleanup pauses before lock release, cleanup
  `RuntimeError` propagation, and the real pump channel carrying typed refusal through adapter
  cleanup. `uv run --locked ruff check .`, `uv run --locked ruff format --check .` (393 files),
  and `uv run --locked mypy src tests` (269 source files) passed. Full repository pytest was not
  run. Checks used fake process streams and app-server behavior only.
- This remains a Task-side offline candidate. ProductRuntime wiring, normal Codex selection,
  quota mediation, wider P2, P3 installed-child recovery, S1/S2, credentials and live authority
  remain open. Startup remains `FIXED_FAKE_V1`; M2 remains open. See the
  [2q delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2q-route-the-codex-task-adapter-through-owner-process-use-requests).

## 193. M2-P2b-2q cancelled-child lock classification accepted offline (2026-11-08)

- Follow-up commit on the Task-side slice fixes the pre-launch cancellation drain when the
  child itself ends with plain `CancelledError`. If its retained source profile lock is still
  held, the pump now marks the path unresolved and raises `ProductProcessUsePumpUnresolved`;
  cancellation propagates only after lock release.
- Verification: focused process-use pump, Codex adapter and runner suites passed 238 tests. The
  real pump-channel regression delivers the typed pre-handler refusal, cancels the child during
  cleanup, and confirms the held source lock is classified unresolved. Ruff, format (393 files),
  mypy (269 source files), `git diff --check` and ASCII checks passed. Full repository pytest was
  not run. Fake-only checks; no process authority or provider action.
- Independent Sol review approved this Task-side slice after reproducing the canceled-child/held-lock
  probe and running 8 focused cancellation regressions.
- ProductRuntime wiring, normal Codex selection, quota mediation, wider P2, P3 installed-child
  recovery, S1/S2 and live authority remain open. Startup remains `FIXED_FAKE_V1`; M2 remains
  open. See the
  [2q delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2q-route-the-codex-task-adapter-through-owner-process-use-requests).

## 194. M2-P2b profile-specific owner pins accepted offline (2026-11-08)

- The owner-operation coordinator now has an immutable pin-set form keyed by exact Project/profile
  membership. Task and quota paths select by the enclosing Task Project and operation profile
  before binding; each binding retains its selected pins and shared coordinator state is unchanged.
  The legacy single-pin constructor remains supported.
- Direct offline tests cover two Project/profile selections, Task and quota binding selection,
  missing/wrong membership refusal before child or handler calls, and invalid duplicate/profile/
  capsule entries. No process, account, model, paid, ProductRuntime wiring, START or live action was
  used.
- Verification: `uv run --locked pytest -q tests/unit/test_product_owner_operation.py
  tests/unit/test_product_runner.py` passed 96 tests. Locked Ruff check and format check passed;
  full `uv run --locked mypy src tests` passed for 270 source files. `git diff --check` and ASCII
  checks passed. Full repository pytest was not run.
- Independent Sol review approved the immutable pin selection on 2026-11-08, reran all 96 focused
  tests, and probed six Task/quota operations across shared and distinct Project/profile mappings.
  No blockers were found. This accepts pin selection only; Runtime composition, quota mediation,
  START and live process-use authority remain open. See the
  [2r delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2r-select-immutable-owner-pins-by-exact-projectprofile).

## 195. M2-P2b-2s owner-mediated Codex quota observation accepted offline (2026-11-08)

- Codex runner composition accepts both owner quota arguments together and forwards the exact
  observation ID and owner port. The owner quota path validates capsule/settings/profile/ID before
  lock acquisition, prepares launch and verifies auth identity before owner launch, uses only the
  owner's restricted streams for the read-only quota protocol, then joins and resolves through the
  owner port. Standalone scoped quota observation remains the path when both owner arguments are
  absent.
- The capsule-pinned profile lock remains held from owner launch entry through external session
  close/join and exact FINISH/ABORT resolution. Only prelaunch paths with no launch entry, typed
  prelaunch refusal/cancellation, or exact RESOLVED release it. Ambiguous launch and failed close,
  join, resolution, or terminal reply retain the lock. Tests use fake owner ports and external
  client methods; no provider process, account, model, paid action, or live operation ran.
- Handler-entered reserved rejection/cancellation sentinels become unresolved owner failures; only
  exact coordinator pre-handler sentinels prove no launch entry. This preserves the profile lock on
  ambiguous outcomes. Independent Sol review approved the implementation on 2026-11-08, reproduced
  the pre-handler and handler-entered sentinel cases, and reran the focused suites: 173 passed.
- Verification: locked Ruff check, format check, full `uv run --locked mypy src tests` (270 source
  files), `git diff --check`, ASCII and docs structure checks passed. Full repository pytest was not
  run. No ProductRuntime, startup, START, controller, or live process-use authority was added. See
  the [2s delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2s-route-codex-quota-observation-through-the-owner-process-use-port).

## 196. M2-P2b-2t private generation composition test seam accepted offline (2026-11-08)

- Added a private direct-construction-only test composition to ProductRuntimeGeneration. It
  validates CODEX_PROCESS_BOUND_V1 owner identity/process, current resource and provider digests,
  retained capsule/generation, and exact Project/profile pin membership before binding runners.
  Codex adapter and quota ports are derived from the opened Product settings, capsule and journal;
  an optional expected settings value must match exactly.
- All Project runners share the same immutable pin set, owner coordinator, generation lease gate,
  dispatch handoff and Codex adapter/quota composition. The coordinator retains the concrete
  generation operation source. The Codex composition's legacy process_boundary is not installed.
  Codex runner settings, including its non-provider errors, are passed to each test-composed runner.
  The retained capsule's physical profile identities are rechecked before binding. Typed test
  boundary requests are checked against context and Project/profile, and the wrapper forces every
  result to refuse emptiness. A fake RESOLVED reply cannot release the profile lock or generation
  lease without the source-backed scope proof.
- Verification: the focused composition regressions passed 9 tests; the complete resource-factory
  suite passed 153 tests, owner-operation tests passed 25, and Codex runner/quota tests passed 148.
  Ruff lint, format (394 files), and mypy (270 source files) passed. `git diff --check` passed.
  Tests ran against the candidate source in the existing locked Python 3.13.12 environment. The
  sandbox UID mapping made the capsule executable-ownership tests unsuitable, so focused checks ran
  in the supported execution context. Full repository pytest was not run.
- Independent Sol review approved the diff and accepted focused test evidence. Ordinary resource
  factory composition, startup, controller, command/control API and parent selection remain
  FIXED_FAKE_V1. This offline seam does not claim successful active cleanup, installed-child recovery,
  process-bound START or live execution.

## 197. M2-R1 missing quota-wait index recovery regression accepted offline (2026-11-08)

- Extended the ProductRunner recovery test to cover unreadable and missing quota-wait records.
  Bounded discovery treats the missing record as due. The locked visit rechecks quota; when the
  profile remains EXHAUSTED, it makes no Attempt, restores a future wait, and suppresses immediate
  rediscovery. This verifies the lost-wait-index failure path without dispatching a provider.
- Updated a hand-built scheduler test double to include the generation process-use gate fields and
  current locked-run lease argument. The cancellation forwarding assertion remains in place.
- Verification: the focused new recovery test and repaired scheduler test passed independently;
  `test_product_runner_recovery.py`, `test_product_runner.py`, and
  `test_product_runtime_scheduler.py` passed 183 tests, and the fake-server
  `test_codex_product_runner.py` suite passed 7. Ruff lint/format on both changed tests and
  `git diff --check` passed. Full repository pytest was not run.
- Independent Sol review approved the test diff and confirmed the public runner calls and fail-closed
  assertions. This closes only the lost-index recovery regression; M2-R1 integrated owner-driven
  resume, profile switching, and M2 exit remain open.

## 198. M2-R1 observer failure after lost wait-index gap reproduced (2026-11-08)

- A disposable offline ProductRunner probe first created a WAITING_FOR_QUOTA Task, removed its wait
  index, then made both fresh quota observations fail. Two owner-style due visits returned
  OBSERVATION_FAILED; discovery still returned the Task after the first failure, the observer ran
  four times across the two visits, and the Task remained WAITING_FOR_QUOTA. This confirms an
  immediate retry loop when the wait index is lost and observation is unavailable.
- The probe covered a missing index. Source inspection confirms the same immediate rediscovery
  when an existing wait record is already expired: observation failure does not advance its
  next_check_at value.
- No provider, process, account, network, or model action was used. No source behavior changed.
- The durable retry schedule and existing-only resource binding described by this gap were
  implemented and accepted offline in section 199. M2-R1 remains open for integrated owner-driven
  resume and profile switching.

## 199. M2-R1 durable quota-observation retry implementation accepted offline (2026-11-08)

- Source commit `ccc48f1` adds a separate atomic Project/Task-scoped observer retry record with
  failed time, positive failure count and bounded next retry time. Retry back-off uses the quota
  base/cap and persists across runner construction. A future retry suppresses discovery and locked
  visits independently of missing or expired normal wait data; malformed retry data blocks rather
  than resetting the schedule. Failed observations do not write quota-exhaustion evidence.
- A successful exhausted observation restores the normal QuotaWait and clears the retry record.
  Task transitions out of WAITING_FOR_QUOTA clear retry data. Retry directory validation is
  existing-only and its identity is included in the Product Runtime fixed directory digest.
- Focused tests cover missing and expired normal waits, fresh-runner persistence, repeated passes
  before retry, due fresh observation, exhausted restoration, Task exit, scoped back-off, malformed
  retry data and directory validation/identity. Focused runner/Runtime suites passed 360 tests and
  three post-suite targeted regressions passed. Locked Ruff lint/format, mypy for src/tests, diff,
  ASCII and local Markdown-link checks passed. Full repository pytest was not run.
- Independent read-only review approved the implementation. No live provider, process, model turn,
  account or paid operation was used. This does not establish integrated owner-driven Codex
  resume/profile switching or M2 exit.

## 200. M2-P3c installed fixed-fake STOP drains terminal-Run Task closure (2026-11-08)

- Extended the installed-wheel fixed-fake recovery smoke with a STOP/drain visit. Generation 2
  starts while the target Task is parked. The parent holds the Task lock while moving a Task with
  a terminal FAILED Run to RUNNING and opening a TaskStore SQLite write transaction, then releases
  the Task lock while retaining the transaction. The installed child selects the Task and retains
  its Task lock while the closure write is blocked.
- A 250 ms STOP returns TIMED_OUT with the durable command still PENDING, the owner STOPPING, the
  child process MATCH and the Runtime owner lock CONTENDED. A synthetic pending START record fails
  the private controller launch predicate against that inspection; this verifies only the launch
  gate, not public START registration or an end-to-end refusal. No candidate is launched.
- Releasing the SQLite transaction lets the child close the Task as FAILED, confirm STOP and exit.
  The STOP command is SUCCEEDED, the owner is STOPPED, the process is ABSENT and the Runtime lock
  is AVAILABLE. The Run remains FAILED with zero Attempts, the Task has closure evidence, and no
  provider invocation exists.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_controller_recovers_partial_proof_and_drains_stop` passed 1 test with 15
  deselected. Ruff lint and format checks for the touched test, plus `git diff --check`, passed.
  Independent read-only review approved this bounded offline evidence. Production source was not
  changed; no live provider, account, model or paid operation ran.
- This closes only the installed fixed-fake Task-closure STOP/drain probe. Cancellation, process
  containment, unknown-effect parking, UNVERIFIED host handling and the full P3 crash matrix remain
  open. No process-bound START selection or M2 exit is established. See the
  [P3c delivery card](M2_DELIVERY_PLAN.md#m2-p3c-drain-terminal-run-task-closure-during-stop).

## 201. M2-P3b exact UNKNOWN revision history assertion accepted offline (2026-11-08)

- Strengthened the installed-wheel partial-proof fixture to scan exact scoped Run revisions from
  revision 1 through the observed failed-scan head. It finds the same Attempt ID with outcome
  UNKNOWN in durable history at revision 4 of 5. The current Attempt head is FAILED because the
  fixed-fake runner automatically reconciles it after the empty-boundary proof; the pending START
  and complete Run head remain unchanged across the subsequent failed retry.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_controller_recovers_partial_proof_and_drains_stop` passed 1 test with 15
  deselected. Ruff lint/format and `git diff --check` passed. Independent read-only review approved
  that the bounded revision scan proves the durable UNKNOWN intermediate revision. No production
  source changed, and no live provider, account, model or paid operation ran.
- This tightens the P3b offline recovery evidence only. It does not close full P3, process
  containment or M2. See the [P3b delivery card](M2_DELIVERY_PLAN.md#m2-p3b-retry-after-a-partial-recovery-proof).

## 202. M2-P3d installed child death during pending STOP accepted offline (2026-11-08)

- Extended the installed-wheel fixed-fake recovery fixture. The generation-1 child holds the
  target Task lock while a terminal FAILED Run's Task closure is blocked by a parent SQLite write
  transaction. STOP remains PENDING with the owner STOPPING, exact process MATCH and Runtime lock
  CONTENDED. Killing the child leaves STOP PENDING, owner STOPPING, process ABSENT and the owner
  lock AVAILABLE; the controller does not treat STOP as successful. Before recovery, the Task is
  still RUNNING without closure, and the Run is FAILED with zero Attempts and no invocation.
- After releasing the TaskStore transaction and lock probe, a fresh START recovers generation 2
  and changes the retained STOP to UNKNOWN. The Run remains FAILED with zero Attempts and no
  invocation; the test makes no claim about Task state after restart. Generation 2 completes STOP,
  reaches STOPPED and releases the owner lock.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
  Ruff lint and format checks for the touched test, plus `git diff --check`, passed. Independent
  read-only review approved the bounded evidence. No production source changed, and no live
  provider, account, model or paid operation ran.
- This is partial P3 evidence only. Cancellation, process containment, unknown-effect parking,
  UNVERIFIED host handling and the complete P3 crash matrix remain open. No process-bound START
  selection or M2 exit is established. See the [P3d delivery card](M2_DELIVERY_PLAN.md#m2-p3d-recover-after-child-death-during-pending-stop).

## 203. M2-P3e delayed owner-lock recovery gate accepted offline (2026-11-08)

- Extended the installed-wheel fixed-fake child-death fixture with a second parent-held
  `LocalOwnerLock`. After generation 1 dies during pending STOP and the owner lock is confirmed
  AVAILABLE, the fixture acquires the same owner lock through a separate local lease. The public
  generation-2 START remains PENDING and returns TIMED_OUT; it spawns no child, observes process
  ABSENT and lock CONTENDED, and leaves the old STOP PENDING.
- Releasing the lease lets the same START recover generation 2 and changes the old STOP to UNKNOWN.
  The FAILED Run remains without Attempts or invocation; final STOP reaches STOPPED and makes the
  owner lock AVAILABLE.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
  Ruff lint and format checks for the touched test, plus `git diff --check`, passed. Independent
  read-only review approved the bounded evidence. No production source changed, and no live
  provider, account, model or paid operation ran.
- This proves only the gate under a parent-held lock lease; it does not prove an inherited
  descriptor or process-tree containment. Cancellation, unknown-effect parking, UNVERIFIED host
  handling and the full P3 crash matrix remain open. No process-bound START selection or M2 exit is
  established. See the [P3e delivery card](M2_DELIVERY_PLAN.md#m2-p3e-gate-recovery-on-delayed-owner-lock-availability).

## 204. M2-P3f unknown process observation refusal accepted offline (2026-11-08)

- Extended the installed-wheel fixed-fake child-death fixture with a typed UNKNOWN process
  observation injected into the parent controller after generation 1 dies during pending STOP.
  Retrying the same generation-2 START returns TIMED_OUT with the command PENDING and no spawned
  child. The inspection and process are UNKNOWN, the owner remains generation 1 STOPPING, the owner
  lock is AVAILABLE, and the old STOP remains PENDING.
- The fixture restores the real process observer in `finally`, then continues the P3e parent-held
  lock refusal and successfully recovers generation 2. The injection is only a controller test
  seam; it does not establish an actual host process-observation failure.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
  Ruff lint and format checks for the touched test, plus `git diff --check`, passed. Independent
  read-only review approved the bounded evidence. No production source changed, and no live
  provider, account, model or paid operation ran.
- This is partial P3 evidence only. Process-tree containment, cancellation, unknown-effect
  parking, UNVERIFIED host handling and the full P3 crash matrix remain open. See the [P3f delivery
  card](M2_DELIVERY_PLAN.md#m2-p3f-refuse-recovery-under-unknown-process-observation).

## 205. M2-P3g unknown owner-lock observation refusal accepted offline (2026-11-08)

- Extended the installed-wheel fixed-fake child-death fixture with an UNKNOWN lock observation
  injected into the parent controller while the real process observation still reports ABSENT.
  Retrying the same generation-2 START returns TIMED_OUT with the command PENDING and no spawned
  child. The overall inspection is UNKNOWN, the owner remains generation 1 STOPPING, the process
  remains ABSENT, and the old STOP remains PENDING.
- The fixture restores the original bound lock observer in `finally`, then continues the P3e
  parent-held lock gate and successfully recovers generation 2. The injection is only a controller
  test seam; it does not establish an actual host lock failure.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
  Ruff lint and format checks for the touched test, plus `git diff --check`, passed. Independent
  read-only review approved the bounded evidence. No production source changed, and no live
  provider, account, model or paid operation ran.
- This is partial P3 evidence only. Process-tree containment, cancellation, unknown-effect
  parking, UNVERIFIED host handling and the full P3 crash matrix remain open. See the [P3g delivery
  card](M2_DELIVERY_PLAN.md#m2-p3g-refuse-recovery-under-unknown-owner-lock-observation).

## 206. M2-P3h installed child recovers after ClaimStart-before-READY failure (2026-11-08)

- The handled-failure fixture calls `start_product_runtime` from an isolated installed-wheel
  subprocess with `_apply_ready` injected to raise after `_apply_claim` succeeds. It records
  generation 1 as RECOVERY_REQUIRED, retains the exact first START as UNKNOWN and releases the
  owner lock. A fresh public controller START recovers and claims generation 2.
- Added a second fixture root and installed-wheel subprocess. At `_apply_ready`, it verifies durable
  generation-1 STARTING state and the exact first START reference, then calls `os._exit(86)` to
  bypass exception handling and cleanup. The parent observes the exit, durable STARTING/PENDING
  state, ABSENT process and AVAILABLE lock. A fresh public controller START recovers and claims
  generation 2.
- Both paths preserve the parked Task, Run and workspace facts across recovery; the Run has zero
  Attempts and no invocation. Generation 2 reaches owner STOPPED through the final STOP.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k
  claim_before_ready` passed 1 test with 17 deselected. The full recovery module passed 18 tests.
  Ruff lint, format, mypy, ASCII and `git diff --check` passed. Independent read-only review
  approved the bounded evidence. No production source changed, and no live provider, account,
  model or paid operation ran.
- The hard exit covers one ClaimStart-before-READY crash point; it does not prove process-tree
  containment, cancellation or the full P3 crash matrix. See the [P3h
  delivery card](M2_DELIVERY_PLAN.md#m2-p3h-recover-installed-child-failure-after-claimstart).

## 207. M2-P2b-2u generation Task coordinator route accepted offline (2026-11-08)

- Added one offline Task visit through a `ProductRuntimeGeneration`-built ProductRunner and its
  shared owner coordinator. An instrumented test adapter receives the ProductRunner request and
  Attempt, sends a typed generation-pinned launch request and correlated ABORT resolution, and
  joins inert streams. The owner handler persists synthetic `OBSERVED` evidence in the temporary
  invocation store. Assertions bind the Project/profile, invocation/Attempt, launch plan digest,
  generation/capsule pins and join receipt; the unresolved owner binding retains the Task/profile
  locks and generation lease.
- The test does not call `CodexAppServerAdapter.execute`. It does not exercise the injected boundary
  callback or establish boundary proof, successful cleanup, unit/cgroup emptiness, host containment,
  process-bound START selection or live execution. No provider process, model turn, account action
  or external write ran.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_runtime_resource_factory.py` passed 158 tests; the focused regression
  passed 1 test with 157 deselected. Ruff lint and format checks for the touched test, plus
  `git diff --check`, passed. Full repository pytest and mypy were not run. Independent read-only
  review approved the narrowed claim. No production source changed.
- See the [2u delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2u-exercise-one-generation-task-through-the-owner-coordinator-offline).

## 208. M2-P2b-2v generation-derived Codex Task adapter accepted offline (2026-11-08)

- Added one Task visit through a `ProductRuntimeGeneration`-built ProductRunner and its shared
  owner coordinator, using the generation-derived `CodexAppServerAdapter.execute` against the
  repository fake AppServer. The test verifies exact Task, Attempt, invocation, Project/profile,
  generation and capsule pins, the launch plan digest, joined-session receipt, and the correlated
  FINISH resolution. Synthetic durable `OBSERVED` evidence supports the owner launch record.
- The resolution handler returns its correlated reply, but the injected fake supervisor is not an
  accepted cleanup supervisor, so generation settlement remains unresolved. The Task visit and
  Task/profile locks remain held, as does the generation lease; `RunnerBusy` prevents another
  visit, the invocation remains DISPATCHED without a receipt, and the boundary callback is not
  called. The parent bounds and cleans up the test worker and fake AppServer.
- This proves no successful scope cleanup, emptiness, host containment or process-bound START
  selection. Ordinary startup remains `FIXED_FAKE_V1`. No real provider or systemd process, live
  model turn, account action, paid operation or external write ran; the fixture simulates a turn.
- Verification: the generation integration, Codex adapter, Codex ProductRunner and ProductRunner
  suites passed 277 tests; the full touched Runtime resource-factory module passed 158 tests;
  `mypy src tests` passed for 271 source files; full Ruff lint and format checks, `git diff --check`
  and the ASCII check passed. Independent read-only review approved the bounded claim. No product
  source changed.
- See the [2v delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2v-exercise-the-generation-derived-codex-task-adapter-offline).

## 209. M2-P3i hard exit before ClaimStart and same-command retry implemented offline (2026-11-08)

- Extended the installed-wheel fixed-fake recovery fixture with a third isolated state root. The
  bootstrap subprocess hard-exits with `os._exit(86)` immediately before `_apply_claim`, after
  registering the START and completing earlier startup preparation. The durable head remains at
  generation 0 with no owner or bound START reference; the command remains PENDING, and the owner
  lock is AVAILABLE after the subprocess exits.
- The public process controller retries that same command ID. The fixture reaches generation 1
  RUNNING, then STOPPED, while preserving exact Task, Run and workspace facts with zero Attempts
  and no provider invocation. This covers only the fixed-fake pre-ClaimStart boundary; it does not
  establish Codex process-scope, systemd, process-tree containment, cancellation, or full P3 safety.
  The fixture has no provider-runtime settings and does not test V2 recovery-capsule retention.
- Verification: `uv run --locked pytest -q
  tests/unit/test_product_process_controller_recovery.py -k claim_failures` passed 1 test with
  17 deselected. The check built and installed the locked wheel in an external Python 3.13.12
  environment. Independent review approved the diff and durable assertions; its rerun could not
  complete in its restricted environment. No production source changed, and no live provider,
  account, model or paid operation ran.
- See the [P3i delivery card](M2_DELIVERY_PLAN.md#m2-p3i-retry-after-hard-exit-before-claimstart).

## 210. M2-P3j parent crash after START intent before child spawn implemented offline (2026-11-08)

- Extended the installed-wheel fixed-fake fixture with a fourth isolated state root. A nested
  installed-wheel parent controller observes the exact START as PENDING at generation 0, with no
  owner, child process, or held Runtime lock. Its `_launch` test seam emits `PRE_SPAWN` and then
  exits abruptly with `os._exit(87)`, proving the crash occurs at the launch boundary before
  `Popen` creates the fixed child.
- The outer process verifies the same START remains PENDING, with no owner generation or process
  observation and an AVAILABLE owner lock. Retrying that same command ID through the public
  controller reaches generation 1 RUNNING and STOPPED, while Task, Run, and workspace facts remain
  unchanged; the Run has zero Attempts and no provider invocation.
- This is fixed-fake evidence for the after-intent/before-spawn point only. It does not prove
  process-scope creation, process-tree containment, cancellation, or the full P3 matrix.
- Verification: the focused installed-wheel test passed 1 test with 17 deselected; the complete
  `test_product_process_controller_recovery.py` module passed 18 tests. Ruff lint/format and
  `git diff --check` passed. Independent review approved the source and assertions. A sandboxed
  2026-11-09 repeat timed out after 120 seconds in the broader installed smoke; the same timeout
  reproduced on unchanged `develop`. At timeout, the first START remained PENDING at generation 0
  with no owner. Diagnostic tracing located the timeout in `ProductRunner.submit` while awaiting
  the threaded configuration snapshot read. The worker completed its SQLite read, but the awaiting
  coroutine did not resume; a direct synchronous read succeeds. Outside the sandbox, the focused
  test and complete module passed again on 2026-11-09. The cause of the sandboxed timeout is not
  established, and that repeat is not acceptance evidence. No production source changed, and no
  live provider, account, model, or paid operation ran.
- See the [P3j delivery card](M2_DELIVERY_PLAN.md#m2-p3j-recover-parent-death-after-start-intent-and-before-child-spawn).

## 211. M2-P3k parent crash before START intent and same-command retry implemented offline (2026-11-09)

- Extended the installed-wheel fixed-fake recovery fixture with a fifth isolated resource root. A
  nested controller hard-exits from the `_register` seam before START intent registration. At that
  point it asserts that the command is absent, generation is 0 with no owner or START/STOP binding,
  and the owner lock is available. The outer process verifies the same facts after child exit.
- Retrying the exact same command through the installed public controller records a successful
  command with its intentional `FIXED_FAKE_V1` execution-basis binding and reaches generation 1
  RUNNING. The test creates no Task or Run. The retry subprocess force-kills the disposable child
  after the RUNNING assertions; it does not establish STOP/drain or Task preservation.
- This proves only the fixed-fake before-intent recovery point. It does not prove process-scope
  creation, process-tree containment, cancellation, Codex launch, or the full P3 matrix.
- Verification: the focused installed-wheel test passed 1 test with 17 deselected, and the complete
  `test_product_process_controller_recovery.py` module passed 18 tests outside the sandbox on
  2026-11-09. Ruff lint/format and `git diff --check` passed after the final test adjustment.
  Independent read-only review approved the test scope and assertions. No production source
  changed, and no live provider, account, model, or paid operation ran.
- See the [P3k delivery card](M2_DELIVERY_PLAN.md#m2-p3k-recover-parent-death-before-start-intent-registration).

## 212. M2-S1 current Codex authentication documentation checked (2026-11-09)

- Checked the current official [Codex authentication documentation](https://developers.openai.com/codex/auth).
  It documents the `file` credential store in `auth.json` under `CODEX_HOME`, alongside `keyring`,
  `auto`, and `ephemeral` alternatives. Harness-generated profile configuration explicitly selects
  `file`; it does not use the documented `auto` fallback.
- The documentation describes `codex login status` as reporting the active authentication method.
  It does not document this command as proving current remote session validity, account/workspace
  identity, or billing. This is a limit of the source claim, not evidence that the command performs
  no network activity.
- Updated the proposed credential protocol, M2 live-admission inventory, and delivery map to
  capture the source and limitation. S1 remains open: no eligibility lifecycle implementation,
  current live authentication, billing evidence, provisioning flow, or live authorization was added.
  No provider command, account, model, credential, or paid operation was used.
- Documentation checks: `git diff --check`, ASCII scan, and local Markdown link checks passed. No
  application tests were run.

## 213. M2-P2b-2w private process-bound owner composition accepted offline (2026-11-09)

- Added a private async `ProductRuntimeGeneration` factory for an already-running
  `CODEX_PROCESS_BOUND_V1` owner. It derives Codex settings, complete Project/profile pins,
  `ProcessBoundaryContext`, and a generation-shared `ProductOwnerOperationCoordinator` from the
  current owner, resource/provider digests and retained exact `RecoveryCapsuleV2`.
- The factory captures the capsule-bound `prelaunch_manager_root`, retains its `ManagerAnchorSnapshot`
  in owner pins, then revalidates and closes the held anchor. Generated Task/quota launch contexts
  carry that manager snapshot. `journaled_spawn_scoped` compares the fresh snapshot against the pin,
  excluding only `observed_at`, before persisting intent or spawning. A changed anchor writes no
  process-use record and calls no spawn function. Omitting this optional pin preserves existing
  non-Product journaled launch behavior.
- The code-owned launch handler validates launch inputs and the held capsule-pinned profile lock,
  creates `ScopeLaunch`, starts `ProcessScopeSupervisor`, and validates exact process-use intent and
  sequence-1 `OBSERVED` readback. Resolution delegates to the existing owner coordinator. The
  generation typed Task boundary refuses because this slice has no accepted current-pass recovery
  evidence source. This factory is not wired to START, parent controller, normal API, CLI or
  environment; startup remains `FIXED_FAKE_V1`.
- Evidence: the composition test uses an injected offline supervisor that captures launch inputs,
  writes typed intent and `OBSERVED` to the disposable SQLite journal, and returns fake streams. It
  does not start a process. The changed-manager test refuses before journal intent and spawn.
  `test_codex_process_use_launch.py` passed 27 tests; the focused resource-factory composition/START
  selector passed 3 tests (157 deselected). Scoped Ruff lint/format, full `mypy src tests` (271
  files), `git diff --check`, and ASCII checks passed using the existing Python 3.13.12 project
  environment. `uv run --locked` could not resolve dependencies because DNS was unavailable. A
  separate full resource-factory module run stalled after 43 tests at
  `test_runner_refuses_missing_snapshot_pin_before_workspace_creation`; that same test also stalled
  when run alone on unchanged `develop`, so the full module is not acceptance evidence. Independent
  review first rejected the missing fresh-anchor comparison; the follow-up review approved the fix.
  No systemd/provider process, live model turn, account action, paid operation or external write ran.
- This remains partial P2 evidence. Process-bound START selection, a recovery-backed typed Task
  boundary, installed-child recovery and full P2/P3 acceptance remain open. See the [M2-P2b-2w
  delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2w-prepare-code-owned-process-bound-productruntime-composition).

## 214. M2-P2b-2x private offline process-bound child startup accepted (2026-11-09)

- `start_product_runtime` now accepts a process-bound basis only when the exact durable pending
  START and launch binding match, the immutable RecoveryCapsuleV2 can be recaptured with the same
  digest and complete Project/profile membership, and a private manager-capture injection is
  supplied. It claims and readies the generation before composing the child from opened Product
  resources, retaining the owner lock on success.
- The private injection is required because the existing owner-process CLI accepts a basis argument.
  The CLI and ordinary command service provide no injection, so a Codex basis through the CLI
  refuses before ClaimStart. The fixed-fake path is unchanged. An injected composition failure
  after READY records `RECOVERY_REQUIRED` and releases the local owner lock. This is offline test
  composition, not production Codex startup or parent/controller selection.
- Four added tests exercise success, missing injection, invalid Project/profile membership, and
  post-claim composition failure. The focused selector passed 5 tests with 160 deselected using the
  existing Python 3.13.12 project environment. Independent review approved the private-injection
  boundary. Scoped Ruff/format, full mypy (271 files), `git diff --check`, and ASCII checks passed
  before the final test-only consolidation; the focused selector passed after that consolidation.
- The full resource-factory module was not run to completion because its known
  `test_runner_refuses_missing_snapshot_pin_before_workspace_creation` hang reproduces on unchanged
  `develop`. No systemd/provider process, live model turn, account action, paid operation or
  external write ran.
- Recovery-backed typed Task boundary, installed-child recovery, parent/controller selection, full
  P2/P3 acceptance and M2 live gates remain open. See the [2x delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2x-exercise-private-offline-process-bound-child-startup).

## 215. M2-P2b-2y active-generation Task-boundary recovery-pass contract accepted offline (2026-11-09)

- Accepted protocol amendment: keep ordinary live cleanup distinct from active Task/Attempt
  recovery. After exact cleanup, descriptor closure, `RESOLVED`, and child/helper joins, the active
  recovery pass acquires the capsule-pinned profile recovery lock and gathers fresh final evidence
  before appending and reading back the exact `PROVEN_EMPTY` event.
- A private one-use capability binds that event to the exact request, owner visit, Task lock and
  generation lease. Retain the profile recovery lock through the final boundary decision and
  issuer-backed consumption under admission before Task writes. Ordinary success/abort cleanup
  gains no journal or Task proof authority, and process restart still requires fenced prior-generation
  recovery.
- Independent contract review accepted the protocol. No implementation or startup selector is
  accepted; the current-generation Task boundary remains fail-closed. See the [2y delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2y-accept-the-active-generation-task-boundary-recovery-pass-contract)
  and [accepted protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-active-generation-task-boundary-recovery-pass-contract).

## 216. M2-P2b-2z ProductRunner proof-consumer gate implemented offline (2026-11-09)

- Added an optional `ProcessBoundaryProofConsumerV2` port. ProductRunner requires it to be paired
  with a typed boundary and a generation process-use gate. Existing typed-boundary callers without a
  consumer retain their behavior.
- Automatic Attempt recovery and explicit reconciliation call the consumer under lease admission,
  after fresh Task/Attempt/invocation checks and before proof-dependent writes. False or raised
  consumption refuses the write; admission closed before consumption leaves the Attempt unresolved.
- Five isolated tests cover automatic recovery, explicit reconciliation, refusal, consumer
  exception, STOP-before-admission and pairing requirements. The standalone test module passed all
  five; scoped Ruff/format and mypy for four changed Python files passed. A focused integration test
  in `test_product_runner_recovery.py` stalls in this environment; the existing typed-recovery
  selector also stalled on unchanged `develop`, so those integration tests are not acceptance
  evidence. Independent review approved the bounded consumer-port slice.
- The ProductRuntime generation does not configure an issuer or this consumer; its active Task
  boundary remains fail-closed. The issuer, profile-recovery-lock pass, fresh `PROVEN_EMPTY` evidence,
  complete P2/P3 acceptance and live gates remain open. See the [2z delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2z-consume-typed-boundary-candidates-under-generation-admission).

## 217. M2-P2b-2y exact-invocation lock-held recovery primitive implemented offline (2026-11-09)

- Added a private exact-target mode to the Codex profile recovery coordinator. It validates every
  retained generation record, then identifies one Task process use by the complete
  `ProviderInvocationKey`. Duplicate or missing Task matches refuse before host observation or
  writes; quota records cannot match this Task-only key.
- The exact-target mode appends and reads back only the selected `PROVEN_EMPTY` event. Its private
  result consumer runs while both the caller generation fence and capsule-pinned profile recovery
  lock remain held. It refuses an active unit and requires prior owner cleanup. A refusal or
  exception releases the lock and retains fail-closed Task behavior.
- After append, it validates and compares the complete generation journal again before calling the
  consumer; any changed membership, predecessor or retained record refuses consumption. The
  callback receives the held lock for consumption-boundary revalidation. Focused tests cover exact
  and duplicate selection, missing invocation, lock retention/failure release, active-unit refusal
  and post-append generation mutation. All 21 tests in
  `test_codex_process_use_recovery.py` passed; scoped Ruff, formatting, mypy, diff and ASCII checks
  passed. Existing profile batch recovery keeps its default behavior. The primitive does not
  grant RUNNING-owner authority, prove child/helper joins or descriptor closure, issue a one-use
  capability, or wire ProductRuntime admission. Active-generation recovery remains fail-closed.

## 218. M2-P2b-2y exact recovery session retains locks through caller decision (2026-11-09)

- Added `recover_profile_process_use_session`, an async context manager that yields the exact
  recovery result and held capsule-pinned profile lock. It retains both profile lock and caller
  recovery fence for the entire caller decision, and releases them on normal exit, exception or
  cancellation.
- Kept `recover_profile_process_uses` as a compatibility wrapper that exits the session before
  returning. Existing batch recovery behavior is preserved.
- The focused Codex process-use recovery module passed 24 tests, including session lock retention
  across an awaited turn and release on success, exception and cancellation. Scoped Ruff, mypy,
  formatting and diff checks passed. No owner authority, issuer, or ProductRuntime wiring is added.

## 219. M2-P2b active Task boundary recovery wired offline (2026-11-09)

- Source commit: `56de690` on `feat/m2-active-recovery-authority`.
- Wired the private process-bound ProductRuntime composition to a same-visit completed-cleanup
  witness, exact-invocation recovery session, and ProductRunner's admission-bound proof consumer.
  Witness issuance requires joined child/helper work, finalized output, released launch-owned
  profile resources, exact terminal `RESOLVED`, and current owner pins. A witness is claimed once
  by its owning Task visit and lease.
- Added distinct active-recovery authority: only a current RUNNING owner with open admission and
  unset cancellation may proceed. It uses no stop authority, selects one exact Task invocation,
  validates stable complete generation history, accepts only the original `OBSERVED` history plus
  its terminal `PROVEN_EMPTY` append, retains the caller fence and profile recovery lock through
  under-admission consumption, and rechecks the full journal before accepting the candidate.
  Cleanup finalizers release recovery resources before the Task lock and generation lease.
- Focused tests cover real SQLite-backed generation-source validation across the exact terminal
  append, owner cancellation refusal, real coordinator witness issuance and claim-once behavior,
  foreign-task and replay refusal, candidate issuance and consumption, STOP during recovery and
  before consumption, session cancellation release, and finalizer ordering. The authority,
  candidate, recovery, finalizer and private-composition selector passed 31 tests. Scoped Ruff,
  format, mypy, diff and ASCII checks passed. Independent review approved the bounded offline slice.
- This does not enable process-bound START through ordinary startup or the CLI. Installed-child
  recovery, full P2/P3 acceptance, S2 live authorization, Role-specific decisions and the remaining
  M2 gates are open. No provider process, systemd action, live model turn, account action, paid
  operation or external write ran. See the [2aa delivery card](M2_DELIVERY_PLAN.md#m2-p2b-2aa-wire-active-task-recovery-to-the-private-owner-composition).

## 220. M2-P2 offline child-composition transport contract accepted (2026-11-09)

- Source inspection found the remaining parent/child gap: ordinary command registration and process
  launch accept only `FIXED_FAKE_V1`; process-bound startup requires a private in-process manager
  capture callable, while the fixed child executable has no mechanism to receive that injection.
- The accepted P2 design already requires parent-owned durable selection, exact binding checks before
  `CLAIM_START`, no fallback, and a private fake-only test composition. It does not define how that
  code-owned child composition crosses the subprocess boundary.
- Proposed an offline-only contract amendment: a private parent test composition selects and pins
  one fixed fake fixture; a fixed test bootstrap invokes the installed startup code with its own
  in-process fake manager-capture and fake process-use-supervisor ports. The fake supervisor owns
  only fake AppServer launch/join/stop and fixture cleanup; it makes no host systemd claim. No
  callable, arbitrary module path, environment selector, manager snapshot, or supervisor identity
  is transported. The standard API, CLI, and environment remain fixed-fake. The child independently
  verifies the exact durable selection and all resource, provider, capsule, physical-identity,
  membership, and fake-fixture pins before claim.
- Independent read-only review approved this bounded contract on 2026-11-09. No implementation or
  parent/controller selection exists yet. The contract grants no live provider/systemd/model/account/
  paid authority, does not prove process containment, and closes no M2 requirement.
- The review clarified that one fixed code-owned bootstrap entrypoint may appear in the private
  `Popen` argv; it cannot be caller-selected or altered, and it grants no execution authority. The
  child checks fake AppServer content identity against its pinned provider settings before claim.
  The clarification was independently approved on 2026-11-09.
- Documentation verification: `git diff --check`, ASCII scan of added lines, and local Markdown path
  and anchor checks passed. No application tests or provider/process actions were run.
- See the [accepted protocol amendment](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-child-composition-transport-amendment)
  and [M2-P2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child).

## 221. M2-P2 offline child-composition OS-port completeness amendment accepted (2026-11-09)

- Implementation inspection found that the accepted child-composition transport contract did not
  enumerate every host-facing operation. The current generation supervisor injection covers launch,
  while active cleanup still calls systemd-backed manager-anchor, exact-unit stop/observation, and
  cgroup inventory/emptiness code. Abandoned-recovery observation ports exist but are not propagated
  through startup, which attempts abandoned recovery before validating the injected composition.
- The accepted amendment requires one complete code-owned fixed composition to be validated before
  any abandoned recovery or `CLAIM_START`. It binds fake manager capture/anchor, exact-unit
  stop/observation, subtree and inventory observation, and fake AppServer spawn to the exact same
  fixture identity. Missing, changed, or unsupported ports refuse with no production fallback.
- The concrete `ProcessScopeSupervisor`, its exact owner/launch checks, joined-session receipt and
  one-use release-ticket semantics must remain. Only its spawn is injected. Fixed composition-bound
  adapters preserve manager/unit identity checks; recovery may inject observations but retains the
  real `PROVEN_EMPTY` append and readback routine. The fixture cannot fabricate terminal proof.
- Installed-child evidence must include successful fake dispatch and STOP/drain, interrupted-owner
  recovery, and fail-closed cases for missing ports, changed pins/manager/unit, nonempty subtree,
  failed stop, failed proof readback, and any attempted host-systemd call. P3 host containment remains
  separate.
- Independent read-only review approved this bounded amendment. It also requires retaining the real
  fake process through join/output settlement/cleanup, preserving journaled intent and OBSERVED
  readback, using the interrupted owner's capsule during recovery, and keeping UNKNOWN/malformed
  observations and cleanup cancellation unresolved. No implementation, tests, processes, or provider
  actions were run for this contract change. It closes no M2 criterion.
- See the accepted [protocol amendment](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-child-composition-os-port-completeness-amendment)
  and [M2-P2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child).

## 222. M2-P2 offline child-composition implementation in progress

- Implemented the private code-owned composition path across parent START registration, fixed child
  bootstrap, pre-recovery/pre-claim validation, generation launch, active cleanup, and abandoned
  recovery. The composition supplies fixed fake manager/anchor, unit, subtree/inventory, and fake
  AppServer ports while preserving the concrete `ProcessScopeSupervisor` and real proof journal.
- Ordinary command registration, normal controller construction, CLI, and environment remain
  fixed-fake. The private controller path pins the code-owned child bootstrap module in argv and
  passes no composition identity or authority through the environment.
- Checks completed: scoped Ruff and mypy pass; thirteen focused process-bound START, composition,
  process identity, cleanup, and inventory tests pass; `git diff --check` passes. The tests verify
  pending START and executable checks before recovery, missing-composition refusal before recovery,
  positive PID/start-time binding, cleanup
  through cancellation with both output pipes reaching EOF, and rejection of malformed profile
  inventory, plus the fixed offline launch's intent-before-spawn and exact `OBSERVED` readback. No
  live provider, host systemd, model, account, paid, or external action was run.
- A source-external Python 3.13.12 installed-wheel `-I` test proves process-bound child START,
  empty child environment, and idle-owner STOP/drain. Initial active-Task probes found that the fake
  AppServer echoed a request sandbox string where the adapter requires normalized effective
  settings. The fixture now maps its two supported sandbox modes into those settings and rejects
  unknown modes; nine focused composition tests pass, as do scoped Ruff, mypy, and diff checks.
  With this candidate fix installed, a fake Codex Task reached `WAITING_FOR_APPROVAL` and its
  invocation receipt was `SUCCEEDED`. The first active STOP probes ran inside the managed sandbox
  and timed out after `asyncio`'s self-pipe `socket.send()` returned `PermissionError`; asyncio
  suppresses that error, leaving its shutdown callback queued while the selector waits. Running the
  same disposable, fixed-fake installed-wheel `-I` probe outside the managed sandbox resolved STOP,
  exited the owner with code 0, and released the lock. Both Task and quota process-use journals
  contain an exact `OBSERVED` event; this clean STOP path did not write `PROVEN_EMPTY`. In a second
  installed-wheel probe, the owner was terminated after the fake Task reached review. A subsequent
  process-bound START resolved recovery, appended `PROVEN_EMPTY` for both Task and quota records,
  started generation 2, and a later STOP exited with code 0 and released the lock. The Task remained
  `WAITING_FOR_APPROVAL`. These probes establish one active Task STOP/drain and one interrupted-owner
  recovery path. Added
  `test_installed_wheel_private_active_task_stop_and_interrupted_recovery` to reproduce both paths
  from an installed wheel; the focused pytest selector passed once outside the managed sandbox. The
  test explicitly skips when run from source or when the sandbox denies socketpair writes. These probes
  do not establish host process containment or cover the full P3 crash/refusal matrix. Full refusal
  coverage and independent acceptance remain open. The wheel was built offline with the exact locked
  Hatchling; no dependency substitution was made. This is partial evidence and closes no M2/P2/P3
  acceptance criterion.
- Revalidated on 2026-11-09 from a wheel built from current `develop`: the process-bound child
  START/STOP selector and active-Task STOP/interrupted-recovery selector both passed in a temporary
  Python 3.13.12 environment containing the installed wheel and test dependencies copied from the
  repository venv, with the editable source finder removed. The outer test process and its isolated
  `-I` child imported the package from that environment. Result: 2 passed in 38.23 seconds. This
  recheck does not cover the separate unknown-inventory retry selector, process-tree containment, or
  the complete P3 matrix.
- See the accepted [transport amendment](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-child-composition-transport-amendment),
  [OS-port amendment](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-child-composition-os-port-completeness-amendment),
  and [M2-P2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child).

## 223. M2-P2b-2ab unknown profile inventory refusal and retry tested offline (2026-11-09)

- Extended the source-external installed-wheel fake Task recovery regression. After the generation 2
  owner is terminated, the test adds an unknown entry to the profile's process inventory and retries
  the exact pending START.
- Recovery fails closed: START remains PENDING, owner generation 2 remains RECOVERY_REQUIRED, the
  owner lock is AVAILABLE, and both Task and quota process-use histories remain at exact OBSERVED
  without PROVEN_EMPTY. After removal of the unknown entry, the same START recovers generation 3,
  appends exact PROVEN_EMPTY events for both process uses, preserves both Tasks at
  WAITING_FOR_APPROVAL, and stops generation 3 successfully.
- The installed-wheel selector passed once outside the managed sandbox on 2026-11-09
  (`1 passed, 19 deselected`). Scoped locked Ruff check/format and mypy passed, as did diff checks.
  No production source changed; the regression uses disposable state and the fixed fake AppServer.
- Independent recovery review approved this refusal/retry scope on 2026-11-09. This is partial
  offline evidence only; it does not prove host process containment or complete P2/P3/M2 acceptance.
- See [M2-P2 delivery card](M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child)
  and [the test](../tests/unit/test_product_process_controller_recovery.py).

## 224. M2-S1b refuse unsupported Codex credential references offline (2026-11-09)

- Codex composition now requires a current Harness profile lookup for Task adapter creation and
  quota observation. Task adapter creation refuses when the lookup is missing, invalid, differs
  from the full pinned Task profile, or reports a non-null `credential_ref`. Quota observation
  refuses when the lookup is missing, invalid, belongs to another profile/provider, or reports a
  non-null reference; it does not compare the full Task-pinned profile. The direct Codex adapter
  also refuses a pinned profile with a reference before starting a provider process. ProductRunner
  selection skips pinned profiles with a non-null reference before quota observation.
- No credential value or auth-file contents are read by this gate. It does not resolve references,
  provision authentication, establish profile eligibility, or change ordinary FIXED_FAKE_V1 startup.
- All Codex runner and ProductRunner tests passed (98 tests), two selected Codex adapter refusal
  checks passed, and the ProductRuntime composition wiring check passed. Repository-wide Ruff
  check/format and scoped mypy for all eight changed Python files passed. Repository-wide mypy
  reported 32 errors in unchanged `tests/unit/test_product_generation_active_recovery.py`; that
  file is outside this change. `git diff --check` and ASCII checks passed. A separate 12-test
  integration command included five tests guarded by the real systemd user-manager availability
  probe; all 12 passed. This exceeded the intended offline test boundary and is not repeated. No
  live provider, model turn, account, paid operation, or external write was used.
- Independent security review passed for this refusal scope. This is one offline enforcement gap only; M2-S1,
  live admission, and the credential lifecycle remain open.
- See the [M2-S1b delivery card](M2_DELIVERY_PLAN.md#m2-s1b-refuse-unsupported-codex-credential-references)
  and [credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md).

## 225. M2-S1 profile drift refused during selection offline (2026-11-09)

- ProductRunner selection now requires the current catalog result to be an exact `CatalogProfile`
  whose complete `AccountProfile` equals the Task-pinned snapshot profile. Missing, malformed,
  changed, or unreadable results skip the candidate and fail closed.
- The full-profile comparison runs before selection work, again after the asynchronous restriction
  check and before quota observation, and after quota observation plus the final asynchronous
  restriction check before returning a selection. Four regressions cover drift before quota, during
  the first restriction check, during quota observation, and during the final restriction check.
- The focused pinned-reference/profile-drift selector passed 5 tests (`73 deselected`). Ruff check
  and format, scoped mypy, and diff checks passed. Independent read-only review approved the source
  and tests; its sandboxed pytest attempt stalled, so it accepted the lead's recorded focused test
  result rather than counting a second test run.
- This is not an atomic catalog check/use lease: a profile can change after the final read. The
  Codex Task adapter factory retains its separate full-profile comparison. No secret reference is
  resolved, authentication or eligibility is established, and ordinary startup remains
  `FIXED_FAKE_V1`. No live provider, model turn, account, or paid operation was used. M2-S1, S2,
  and full M2 acceptance remain open.
- See the [M2-S1 delivery card](M2_DELIVERY_PLAN.md#m2-s1-close-live-admission-contracts-enforcement-and-evidence-gaps)
  and the prior [credential-reference gate](MASTER_PLAN.md#224-m2-s1b-refuse-unsupported-codex-credential-references-offline-2026-11-09).

## 226. M2 Codex systemd scope integration evidence (2026-11-09)

- The host's user systemd manager is reachable for disposable transient-scope tests. Three explicit
  locked-uv runs of `tests/unit/test_codex_scope_launch.py` passed 3, 3, and 5
  `requires_user_manager` cases respectively (11 total; the remaining cases were deselected).
- The real-scope cases use only the fake AppServer or small helper processes. They verify the exact
  allowlisted child environment, inherited profile-lock retention after runner release/death,
  exact scope-empty cleanup, termination of a session-escaping descendant and a nested-cgroup child,
  refusal when cgroup emptiness is unproven, duplicate-unit refusal without stopping the existing
  unit, and cleanup limited to the selected profile while leaving another profile's unit untouched.
- This provides current-host evidence for the Codex scope-launch layer. It does not run real Codex,
  a model turn, account mutation, or paid action. It does not connect real systemd scopes to the
  installed-wheel Product owner recovery/STOP path. Full P3 cancellation, crash/refusal and owner
  integration acceptance remain open; do not infer it from these component tests.
- See the [M2-P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain)
  and the [scope-launch tests](../tests/unit/test_codex_scope_launch.py).

## 227. M2-T1 submission and resume surface decision (2026-11-09)

- User decision: an accepted Product Task submission received while Runtime is stopped is persisted
  and waits for the next START. Include a Task-scoped resume route in the Product Task API.
- The HTTP handler still cannot dispatch or recover a Task directly; the existing Product owner
  retains admission, recovery and drain authority. Behavior for a resume request while Runtime is
  stopped or STOPPING remains undecided.
- This resolves only those two T1 product choices. Request idempotency, exact status projection,
  cancellation and review replay, result-byte response details, authorization and owner queue
  delivery still require contract review. No Product HTTP route is implemented.
- See the [T1 API proposal](M2_PRODUCT_TASK_API_PROPOSAL.md) and [delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 228. Current local Codex CLI version does not match supported pin (2026-11-09)

- A read-only `/home/sr/.local/bin/codex --version` check returned `codex-cli 0.167.0`. The
  code-level adapter and vendored protocol remain pinned to `0.166.0`; `CODEX_RUNNER.md` states
  that unknown, older and newer versions are refused. The installed local binary therefore cannot
  be used for current-path M2-S2 evidence without a separate compatibility update.
- The official [Codex CLI 0.167.0 release](https://github.com/openai/codex/releases/tag/rust-v0.167.0)
  is dated 2026-11-06. This citation establishes the upstream release identity, not compatibility
  with the Harness adapter.
- Only `--version` ran. No App Server handshake, profile/authentication read, quota observation,
  provider Task, model turn, account action or paid operation occurred. S2 remains open pending
  current App Server version verification of a supported binary and new bounded live-check authorization.
- See the [M2 live-admission inventory](M2_LIVE_ADMISSION.md#evidence-matrix), [runner pin](CODEX_RUNNER.md)
  and [S2 delivery card](M2_DELIVERY_PLAN.md#m2-s2-obtain-bounded-current-path-live-evidence).

## 231. M2-P3 systemd-backed fake-owner test composition design accepted offline (2026-11-09)

- Independent architecture review approved a separate exact test-only composition for the installed
  Product owner path. It preserves `ProductOfflineComposition` as the complete fake process-port
  path and uses the pinned fake AppServer with real systemd manager, unit and cgroup operations.
- The proposed persisted basis `CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1` binds the selected composition
  across START and recovery. Cross-mode owner, command, capsule and journal mismatch must refuse
  before host observation, Task scan, ClaimStart, process-use mutation or stop.
- The ordinary Product startup selector remains `FIXED_FAKE_V1`; this design grants no real Codex,
  account, credential, model, paid or external-write authority. No implementation or process test
  ran in this slice. Full P3 acceptance remains open.
- See the [process-boundary protocol amendment](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-design-m2-p3-systemd-backed-fake-owner-test-composition),
  and [P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain).

## 229. M2 ProductRunner fake-AppServer path passed with real scopes (2026-11-09)

- `/home/sr/.local/bin/uv run --locked pytest -q tests/unit/test_codex_product_runner.py` passed
  7 tests. The user-manager-gated cases used the fake AppServer in actual disposable systemd user
  scopes; test state remained in temporary directories and the fixtures stopped their units.
- Coverage includes the Codex adapter and quota path through ProductRunner, Task and Run evidence,
  an approval-backed artifact and review closure, same-profile continuation with a fresh thread and
  checkpoint, generation handoff binding, guard refusal and TEST_ONLY provenance refusal.
- No real Codex CLI, provider-backed App Server, profile credentials, account, model turn or paid
  operation was used. This verifies direct ProductRunner with the fake server and real host scopes,
  not the installed-wheel Product owner recovery/STOP path or complete M2-03/P3 acceptance.
- See the [test module](../tests/unit/test_codex_product_runner.py), [P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain)
  and [scope evidence](MASTER_PLAN.md#226-m2-codex-systemd-scope-integration-evidence-2026-11-09).

## 230. Pinned Codex CLI candidate found (2026-11-09)

- PATH continues to resolve `/home/sr/.local/bin/codex` to `codex-cli 0.167.0`, outside the
  adapter and vendored protocol pin `0.166.0`. A separate release-directory executable exists at
  `/home/sr/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex`.
- Invoking that explicit candidate with isolated empty `HOME` and `CODEX_HOME` and only `--version`
  returned `codex-cli 0.166.0`. This confirms a candidate executable is available; it does not
  establish its App Server `initialize.userAgent`, profile isolation or live admission behavior.
- No App Server handshake, profile/authentication read, quota observation, provider Task, model turn,
  account action or paid operation occurred. The previous ten-turn authorization remains exhausted.
  M2-S2 still requires a new bounded authorization and current-path evidence; binary discovery alone
  grants no permission.
- See the [M2 live-admission inventory](M2_LIVE_ADMISSION.md#evidence-matrix), [runner pin](CODEX_RUNNER.md)
  and [S2 delivery card](M2_DELIVERY_PLAN.md#m2-s2-obtain-bounded-current-path-live-evidence).

## 232. M2-P3 systemd fake-owner composition implemented with host gate (2026-11-09)

- Added the exact private `ProductSystemdFakeComposition`, its isolated child entrypoint and the
  persisted `CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1` basis. `ProductOfflineComposition` remains the
  complete fake-port implementation. Ordinary command registration and Product startup remain
  `FIXED_FAKE_V1`.
- Basis agreement is checked at registration, parent launch, child startup, abandoned-owner
  recovery, process-bound owner preparation and owner-operation pinning. The new host-gated
  installed-wheel test uses only the digest-checked code-owned fake AppServer and checks exact
  systemd unit/cgroup evidence, owner STOP empty proof and a same-mode clean restart.
- The Product SQLite CLAIM_START reducer accepts this basis only when it exactly matches the
  pending START basis and requires a recovery capsule digest. Shared `ClaimStart` and
  `RecoverAbandoned` validators require that digest for both process-bound bases. Offline
  registration/claim/READY/reopen, basis mismatch and missing-digest refusal tests cover the new
  mode; existing FIXED_FAKE_V1 and CODEX_PROCESS_BOUND_V1 tests remain passing.
- Source-level focused verification on 2026-11-09: the selected controller and
  `test_product_offline_composition.py` cases passed 26 tests; 8 focused owner-operation tests also
  passed. A branch wheel built with cached locked Hatchling 1.27.0 was installed in a disposable
  `/tmp` virtual environment. Two systemd-basis registration/recovery refusal tests passed from that
  installed wheel. The installed-wheel systemd Task/STOP test was initially blocked because its
  fixture pinned a copy of Python as each systemd tool. The fixture now pins private copies of the
  actual local tools plus the actual user-manager/cgroup roots. The user manager is reachable, but
  the supported Python 3.13.12 runtime has no `os.pidfd_open`; the test now skips at this
  prerequisite. No host Product owner scope result is claimed. See section 235. Ruff lint/format
  and scoped mypy passed. `uv sync --locked` could not finish
  because DNS was unavailable for cached-missing `idna==3.20`. The full generation-active recovery
  module was blocked by a baseline test fixture that omits required
  `_ProductRuntimeOwnerComposition.offline_composition`; existing installed fixed-fake tests could
  not run from the reused editable environment.
- Follow-up SQLite verification passed 5 focused tests, including reducer-level missing-digest
  refusal when contract validation is bypassed and digest requirements on both shared models.
  Ruff lint/format, scoped mypy, `git diff --check` and ASCII checks passed.
- This is partial implementation evidence only. Real Product owner systemd execution, same-mode
  abandoned-owner recovery, cross-mode abandoned-owner refusal on a supported manager, cancellation,
  broader crash/refusal paths and complete P3 acceptance remain open. No real Codex CLI, account,
  credentials, model turn, network provider, paid operation or external write was used.
- See the [P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain),
  [accepted design](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-design-m2-p3-systemd-backed-fake-owner-test-composition)
  and [systemd scope evidence](MASTER_PLAN.md#226-m2-codex-systemd-scope-integration-evidence-2026-11-09).

## 233. M2-W1 Reviewer/Tester proposal prepared for user review (2026-11-09)

- Prepared [docs/roles/reviewer-tester.md](roles/reviewer-tester.md) as a draft for individual user
  collaboration. It recommends a read-only review of one exact Developer result, criterion-linked
  findings, and an `APPROVE` or `REJECT` verdict without editing the result or replacing user review.
- The proposal recommends a read-only snapshot pinned to the Developer result commit and no tools
  or skills by default. Workspace choice, permitted checks, verdict format, exact instructions,
  tools, permissions, skills and limits still require the user's approval.
- This is not an approved Role definition, registration, activation or behavior trial. No Role or
  workflow implementation has begun; W1 and W2 remain open.

## 234. M2-T1 Product Task API defaults prepared for user review (2026-11-09)

- The [T1 API proposal](M2_PRODUCT_TASK_API_PROPOSAL.md) now recommends defaults for request
  identity and retention, canonical request comparison, Project revision pinning, durable owner
  delivery, Task status projection, cancellation, review identity/replay, artifact bytes and local
  Project authorization.
- The recommendations preserve the existing TaskStore, ProductRunner, artifact-content and Runtime
  owner boundaries. They are unaccepted proposals; no Product route, request store, cancellation
  storage, review actor mapping or UI action is implemented.
- The user has already chosen to retain submissions until the next START and include a Task-scoped
  resume route. Delivery of an explicit resume request while Runtime is STOPPED or STOPPING remains
  pending user review. T1 implementation and independent contract acceptance remain open.

## 235. M2-P3 host gate reports Python pidfd prerequisite (2026-11-09)

- The installed-wheel systemd fixture now pins private copies of the actual `systemctl`,
  `systemd-run`, `busctl` and `env` binaries plus the actual user runtime and cgroup roots. This fixes
  the earlier fixture that used a copied Python executable as each systemd command.
- The host user manager is reachable, but the supported Python 3.13.12 runtime lacks
  `os.pidfd_open`, required by the pinned manager-anchor path. The test now skips explicitly at this
  prerequisite; no host Product owner scope, STOP proof or restart result is claimed.
- The P3 host containment and recovery matrix remains open. Offline composition evidence does not
  close P3. No real Codex CLI, credentials, provider, model turn, paid operation or external write
  was used.
- See the [P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain)
  and [host fixture test](../tests/unit/test_product_process_controller_recovery.py).

## 236. M2-T1 API decisions and Reviewer/Tester boundaries accepted (2026-11-09)

- Independent read-only review and user approval closed the T1 behavior decisions in section 234.
  The user approved the recommended request identity and canonical comparison, exact-revision
  snapshot selection, durable delivery, status, cancellation, review, artifact access and local
  operator defaults. The user decided that submissions received while Runtime is STOPPED or
  STOPPING, and Task-scoped resume requests received while Runtime is STOPPED or STOPPING, are
  durably queued until the next START and cannot dispatch in the stopping generation.
- The pure `ProductTaskSubmissionRequest` contract is implemented. It validates the Project and
  caller request IDs, expected revision, goal, acceptance criteria and constraints; emits bounded
  canonical JSON and an index SHA-256. It creates no Task, storage record, route or dispatch
  authority. Focused checks passed; durable Product request storage, owner reconciliation and the
  HTTP surface remain open.
- The user accepted the proposed Reviewer/Tester boundaries in section 233. The draft now records
  the agreed purpose, workspace and read-only inspection limits, checks, verdict, tools, permissions
  and skills. It remains a proposal until converted into a versioned Role definition; no Role has
  been registered or activated.
- See the [T1 proposal](M2_PRODUCT_TASK_API_PROPOSAL.md), [delivery plan](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path)
  and [Reviewer/Tester draft](roles/reviewer-tester.md).

## 237. M2 Reviewer/Tester definition v1 implemented offline (2026-11-09)

- The user approved Reviewer/Tester Definition v1 on 2026-11-09. The exact accepted instructions
  are recorded in [the Role definition](roles/reviewer-tester.md), with approval source `4c95999`.
- The passive `reviewer_tester_role()` factory returns immutable `RoleDefinition` revision 1 with
  empty capability and permission declarations. It performs no catalog registration or activation;
  the Developer -> Reviewer workflow and runtime permission enforcement remain unimplemented.
- Independent review approved the definition and its boundaries. Focused Role checks passed, and
  the source instructions mechanically match the approved document. No Role Task or behavior trial
  was created or run.
- See the [W1 delivery card](M2_DELIVERY_PLAN.md#m2-w1-agree-reviewertester-individually),
  [role source](../src/agent_harness/roles/reviewer_tester.py) and
  [focused tests](../tests/unit/test_reviewer_tester_role.py).

## 238. M2-T1 durable submission queue protocol accepted (2026-11-09)

- The [Product submission queue storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md) passed
  independent read-only design review. It defines project-scoped idempotency, canonical request
  retention, snapshot and Task ID pinning, bounded queue pages, exact Task/Run reconciliation, and
  cross-store crash ordering in a dedicated Product storage format.
- It preserves owner-only Task reconciliation and active-generation dispatch admission. Runtime/API
  composition may open only an existing configured store. The fixture submission catalog remains
  separate. The standalone SQLite queue implementation is recorded in section 239.
- User-selected STOPPED/STOPPING submission retention and STOPPED/STOPPING resume queueing are
  recorded. New submissions received during STOPPING cannot dispatch until a later START.
- See the [M2-T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path)
  and [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md).

## 239. M2-T1 standalone Product submission store implemented and accepted offline (2026-11-09)

- A separate Product SQLite store implements explicit initialization, existing-file-only opening,
  canonical request validation, Project-scoped exact replay, pinned snapshot and stable Task IDs,
  bounded queued pages, and monotone reconciliation evidence. It does not create Task or Run records,
  authorize submissions, or grant owner dispatch authority.
- Independent review approved the implementation and its store-specific failure matrix. Focused
  coverage includes request boundaries, replay and conflict, Project scope, snapshot pinning, page
  high-water behavior, reconciliation, schema and row corruption, SQLite busy handling, concurrent
  duplicate registration, and process exit before and after registration/reconciliation commits.
- The Product store, request contract and fixture submission storage suites passed together: 59
  tests. Scoped Ruff lint/format, mypy, ASCII, local Markdown-target and diff checks passed.
- The Product API, owner reconciliation, cancellation/review storage, cross-store Task/Run crash
  ordering, and UI remain open. User-approved submissions received while Runtime is STOPPED or
  STOPPING remain distinct from the separately queued Task-scoped resume requests.
- See the [storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), [state contracts](CONTRACTS.md),
  [focused tests](../tests/unit/test_sqlite_product_submissions.py), and [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 240. M2-P3 libc pidfd fallback and manager-context host gate (2026-11-09)

- The supported Python 3.13.12 runtime does not expose `os.pidfd_open`. The manager-context helper
  now prefers that Python API when present and otherwise calls libc `pidfd_open` through ctypes with
  an explicit signature. It rejects non-integer and out-of-range PIDs before either call and maps
  libc errno failures to the existing unavailable error.
- Tests force the libc fallback, check descriptor non-inheritance and liveness, reject invalid PIDs
  before C lookup, and verify errno mapping. The focused manager-context suite passed 42 tests;
  scoped Ruff lint/format and mypy passed. Independent read-only review approved the fallback and
  bounds.
- The installed-wheel host gate now also checks the actual system manager MainPID and read-only
  access to its cgroup and mount namespace descriptors. An attempted fake-only smoke entered
  `RECOVERY_REQUIRED` during process-bound child START bootstrap with `PermissionError` opening
  `/proc/<manager-pid>/ns/cgroup`, before any provider invocation. Direct read-only checks also
  denied both namespace opens in this execution environment. The exact smoke now skips here at the
  required manager-context capability. Independent review approved that skip gate. It is a test
  preflight only and provides no manager identity proof or process-containment authority.
- No successful installed Product owner Task, STOP, restart or host containment result is claimed.
  The full P3 crash/refusal, cancellation and containment matrix remains open. No real Codex CLI,
  credentials, provider, model turn, paid operation or external write was used.
- See the [P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain)
  and [focused manager-context tests](../tests/unit/test_codex_manager_context.py).

## 241. M2-T1 one-record submission owner reconciliation helper accepted offline (2026-11-09)

- `ProductSubmissionReconciler` processes at most the oldest queued Project submission per call and
  holds the generation lifetime lease and admission section from queue read through reconciliation
  marker. Closed admission defers before reading the queue.
- The helper calls only idempotent `ProductRunner.submit`; it verifies the exact Task inputs and
  stable initial `run.1` record from authoritative Task and execution stores before recording the
  Task revision and initial Run ID. It never dispatches or recovers a Task.
- Focused reconciler and SQLite Product submission store suites passed 35 tests. Scoped Ruff lint,
  format, and mypy passed. Independent read-only review approved the primitive; its focused 11-test
  suite also passed.
- Unit fakes do not establish integration with the SQLite stores and real ProductRunner, a real-gate
  STOP/cancellation race, owner-loop or Runtime resource wiring, or HTTP routes. Those remain open.
  No live provider, model turn, account mutation, paid operation, or external write was used.
- See the [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path),
  [queue protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md),
  [reconciler](../src/agent_harness/runtime/product_submission_reconciliation.py), and
  [focused tests](../tests/unit/test_product_submission_reconciliation.py).

## 242. M2-T1 Product Runtime pins the existing submission queue (2026-11-09)

- Added the fixed `product-submissions.sqlite` path and an existing-only
  `SQLiteProductSubmissionStore` handle to Product Runtime resources. The parent pins its file
  identity through metadata-only checks; the child includes it in supported-format preflight,
  opens it without initialization, and validates the same identity before ClaimStart.
- Bumped the Product-only canonical fixed-resource digest to format v2 / binding version 2 and
  added the eighth database. The Runtime control-store format and EMPTY_OWNER_ONLY and
  FIXTURE_DISPATCH bytes are unchanged. Queue provisioning remains an explicit setup operation;
  owner-loop consumption, queue reconciliation wiring, and API routes are not added.
- Upgrade boundary: a cleanly STOPPED v1 owner may start a new v2 generation after explicit queue
  provisioning. An abandoned or recovery-fenced v1 owner must be recovered with the original
  seven-store implementation before provisioning; after the queue exists, the v2 digest refuses
  automatic v1 abandoned-owner recovery. No digest migration or inference is implemented.
- Verification: the focused Product resource and command-service suites passed 34 tests; the
  parent/child, setup, missing/foreign/replaced queue, and canonical digest selection passed 7 tests;
  the fixed-file replacement refusal matrix passed 26 tests; the Runtime control suite passed 67
  tests. Two upgrade-boundary tests also passed: a cleanly STOPPED owner with a retained prior
  digest claims the v2 digest, and an abandoned owner with a prior digest is refused without
  control-state mutation. Scoped Ruff, format, mypy, ASCII, local Markdown-link, and diff checks
  passed.
- See the [Product Runtime resource protocol](PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md),
  [recovery protocol](PRODUCT_RUNTIME_RECOVERY_PROTOCOL.md),
  [process-controller protocol](PRODUCT_RUNTIME_PROCESS_CONTROLLER_PROTOCOL.md),
  [submission storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 243. M2-T1 owner-loop delivery and pristine recovery (2026-11-09)

- The tracked Product owner turn now checks the configured Project submission queues in bounded
  fair rotation before scheduler discovery. It reconciles at most one record per turn and returns
  after the marker; a later tracked turn may visit the Task. It first validates the exact active
  generation, owner lock, resource identity, manifest and provider configuration; a failed check
  returns FENCED before queue access. Deferred admission or reconciliation failure prevents
  scheduler work for that turn. No detached queue worker or HTTP route was added.
- Abandoned-generation recovery reads queue evidence before recovery for every Task. It skips only
  exact pristine `ProductRunner.submit` crash states: PENDING with no current Run and either no
  `run.1` bundle or its exact initial bundle, or RUNNING with the exact initial `run.1` bundle.
  Queue scope and immutable inputs, snapshot Project revision, evaluation-plan digest, Task journal
  revision, timestamps and empty Run contents are checked. Cross-kind, terminal-QUEUED, mismatched,
  advanced, malformed or unreadable evidence yields `GLOBAL_UNSAFE`.
- Focused owner delivery, reconciliation and recovery tests passed 26 tests; the existing recovery
  scan checks passed 3 tests. The tests establish one-record fair rotation, queue-before-scheduler
  ordering, real generation-gate drain through marker, no dispatch during reconciliation, refusal
  of forged partial submissions, and durable fencing with zero queue reads after manifest
  invalidation. Scoped Ruff lint/format and mypy on the two source and three test files, plus ASCII,
  local Markdown-link and diff checks passed. The full recovery module did not produce an exit
  result in this sandbox; host-gated P3 integration and HTTP routes were not verified by this slice.
- User-approved STOPPING behavior remains explicit: submissions and Task-scoped resumes queue until
  the next START and cannot dispatch in the stopping generation. Owner-loop queue delivery does not
  implement cancellation or review persistence.
- See the [T1 queue protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), [M2 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path),
  and focused [recovery](../tests/unit/test_product_runtime_submission_recovery.py),
  [reconciliation](../tests/unit/test_product_submission_reconciliation.py), and
  [owner-loop](../tests/unit/test_product_runtime_resource_factory.py) tests.

## 244. M2-T1 queue-only Product submission HTTP route implemented (2026-11-09)

- Added `POST /api/v1/product/projects/{project_id}/tasks` as a Product-only route separate from
  fixture handlers. The route validates bounded caller intent, the exact current Project revision,
  the configured Product Project/Role binding, and an approved pre-existing Product snapshot
  selected by a server-owned exact-revision selector. It stores the immutable request in the
  Product submission queue and returns the durable Task identity with separate delivery state and
  no synthesized Task state.
- The route does not create Product resources, Projects, snapshots, Tasks or Runs; it does not start
  Runtime, dispatch, recover, or call ProductRunner. Submissions accepted while Runtime is STOPPED
  or STOPPING remain queued for the next START under the previously accepted owner protocol. The
  default launcher does not compose this route; an embedding must explicitly provide existing
  Product Runtime resources and the snapshot selector.
- Focused route checks passed 9 tests for queue-only acceptance, stable identity replay across
  Project revision drift, changed-content conflict, stale revision, unbound Project, rejected
  caller execution pins, mismatched snapshot revision, blank/control text and no-store responses.
  Scoped Ruff, format and mypy checks passed. Independent architecture review returned PASS. The
  focused route tests use a direct ASGI invocation because this sandbox's TestClient/AnyIO portal
  blocks even for a minimal FastAPI application; the route's AnyIO executor adapter is replaced in
  those tests, while the actual loopback guard middleware and route handlers execute. Route service
  tests use in-memory storage ports; they do not establish SQLite-to-HTTP composition or launcher
  integration. The standalone SQLite queue remains separately accepted.
- This does not implement Task list/detail/artifact, cancellation, review, resume storage/delivery,
  Runtime-root/CLI composition, the Product UI, or end-to-end API/owner delivery. No live provider,
  model turn, account mutation, paid operation or external write was used.
- See the [Product API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [submission storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), and focused
  [route tests](../tests/unit/test_product_task_submission_api.py).

## 245. M2-T1 explicit existing-resource Product API launcher composition (2026-11-09)

- Added launcher flags for an existing Product state root, Runtime ID and bounded server-owned
  Project-revision snapshot bindings. This enables only the queue-only Product submission route;
  default and fixture modes remain separate, and startup does not start Runtime or dispatch Tasks.
- Composition pins the pre-existing Runtime binding before and after resource open, validates that
  selected Projects belong to the Runtime, and refuses invocation-store migration before opening
  constructors. It never provisions or repairs Product state. Startup errors are sanitized.
- The focused checks cover exact binding selection, malformed and duplicate binding refusal,
  existing-resource composition, root binding drift, CLI argument combinations, and refusal to
  migrate invocation store formats v2 and v3 without writes, plus a successful v4 open without file
  changes. Locked scoped Ruff, format and mypy checks and launcher syntax/help checks passed.
  Independent architecture review returned PASS. Full repository tests were not run.
- The explicit mode is documented as offline fake-only. No Product UI, Runtime start, Task
  dispatch, resume route, cancellation/review route, live provider, model turn, account mutation,
  paid operation or external write is enabled.
- See the [Product API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [submission storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md),
  [delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path),
  [launcher](../launcher.sh), and focused
  [serve composition checks](../tests/unit/test_product_task_api_serve.py).

## 246. M2-T1 bounded Product Task list API implemented (2026-11-09)

- Added `GET /api/v1/product/projects/{project_id}/tasks`. It returns one bounded current
  TaskStore page for a Product Project that is still bound to its Runtime Role. The page size is
  1-128 (default 50), and its canonical base64url cursor is bound to the Project.
- The response contains only Task ID, Task state and journal revision, current Run ID, and Task
  timestamps. It omits goal text and queued submissions that do not yet have a TaskStore record.
  Foreign Projects/cursors, fixture Tasks, mismatched Run scopes, invalid query values and unreadable
  stores fail closed with sanitized no-store responses. The route performs no Task or Run writes.
- The focused Product API module passed 19 tests, and two existing TaskStore pagination tests passed.
  Scoped Ruff, format and mypy checks passed. OpenAPI checks cover the page and cursor bounds. The
  direct ASGI tests use in-memory Product ports; they do not claim end-to-end HTTP reads against a
  configured SQLite Runtime root. Independent read-only architecture review returned PASS. No full
  repository suite, live provider, model turn, account
  mutation, paid operation or external write was run.
- Task detail, artifacts, cancellation, review, resume storage/delivery, Product UI and end-to-end
  Task API/owner delivery remain open.
- See the [Product API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path),
  [queue protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), and focused
  [Product API tests](../tests/unit/test_product_task_submission_api.py).

## 247. M2-T1 read-only Product Task detail API implemented (2026-11-09)

- Added `GET /api/v1/product/projects/{project_id}/tasks/{task_id}` to the explicitly composed
  Product router. It validates both opaque IDs and pinned resources, then confirms the current
  configured Project/Role binding before one exact Project/Task TaskStore lookup. Absent, foreign,
  and fixture Tasks return the same sanitized no-store not-found response; the handler does not
  scan other Projects or Tasks.
- The response projects the exact Task journal snapshot ID, goal, constraints, acceptance criteria,
  state, revision, and timestamps. A present current Run pointer must resolve to the exact scoped bundle,
  match the Task snapshot and immutable inputs, and have PRODUCT Task provenance; otherwise the
  detail read fails closed. Run state, timestamps, and storage revision are read from that bundle.
- At most 128 Task-declared result/validation references are resolved individually through exact
  execution history lookup. The response includes artifact ID, producing Run ID, SHA-256, byte
  count, media type, timestamp, and category. It exposes no bytes or paths and does not claim byte
  verification. Evidence names the Task journal revision and the current Run storage revision when
  present. This is limited snapshot/revision evidence, not complete configuration, review or closure
  provenance. The route performs no writes, reconciliation, dispatch, recovery, or owner startup.
- Verification: the focused Product API module passed 32 tests using in-memory Product ports and
  direct ASGI requests, including 129-reference rejection, foreign and mismatched artifact
  evidence, and sanitized TaskStore/Run-store read failures. Scoped Ruff lint/format and mypy passed
  for the API and test module;
  `git diff --check`, 7-bit ASCII, and local Markdown link checks passed. The regular `uv run`
  attempt could not fetch the locked `langsmith==0.14.12` wheel because network DNS is unavailable;
  the passing checks used the existing Python 3.13.12 project virtualenv with `PYTHONPATH` pinned to
  this worktree's `src`. These tests do not establish SQLite-through-HTTP integration. No full
  repository suite or live provider operation was run. The initial implementation review returned
  APPROVE with no blockers; the later snapshot-ID response addition has not had a separate review.
- Artifact-byte GET, cancellation, review, resume storage/delivery, Product UI, and end-to-end
  SQLite owner delivery remain open. The user-approved STOPPED/STOPPING decision remains: queued
  submissions and future Task-scoped resume requests wait for the next START; neither dispatches in
  the stopping generation.
- See the [Product API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
  [focused Product API tests](../tests/unit/test_product_task_submission_api.py).

## 249. M2-T1 Task-resume storage and delivery protocol accepted offline (2026-11-09)

- Independently reviewed and accepted the implementation protocol for the user-approved
  Task-scoped resume route. Requests use a separate Product-only `product-task-resumes.sqlite`
  resource, with append-only delivery claims, bounded Project pages, and an explicit upgrade from
  the current fixed-resource digest v2 to v3. The protocol does not reuse fixture cancellation data
  or the Product submission queue.
- Owner delivery recovers before forward progress. A ProductRunner-owned facade retains the normal
  Task-lock-before-lifetime-lease order, acquires only one lifetime lease, and uses short admission
  sections for queue markers and existing provider-boundary operations. It does not call public
  `recover()` or `run()` from inside that lease. Safe requeue requires exact post-claim Task/Run/
  Attempt lineage and evidence that no invocation crossed dispatch; missing or ambiguous facts stay
  unresolved. STOPPED/STOPPING requests remain queued until the next START and cannot dispatch in
  the stopping generation.
- Independent architecture review returned PASS after revising the lease call path, request/claim
  transitions, and `NOT_STARTED` evidence rules. Documentation checks passed: `git diff --check`,
  7-bit ASCII, and local Markdown-link validation. No source code, tests, or Runtime behavior
  changed; resume storage, route schemas, resource provisioning and owner delivery remain
  unimplemented.
- See the [Task resume protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 250. M2-T1 pure Product Task resume request envelope implemented (2026-11-09)

- Added the frozen schema-v1 `ProductTaskResumeRequest` envelope with Project ID, exact Task ID and
  caller request ID. Its canonical compact ASCII JSON includes the schema version and is bounded to
  512 bytes; SHA-256 is an index digest and exact comparison retains canonical JSON. The model
  rejects unknown fields and grants no Task existence, persistence, owner-admission or dispatch
  authority.
- Exported the model from `agent_harness.contracts` and documented its implemented limits in
  [CONTRACTS](CONTRACTS.md). Product Task resume storage, HTTP schemas and owner delivery remain
  unimplemented; the separately accepted storage protocol remains the implementation boundary.
- Verification: 4 focused contract tests passed. Ruff lint, format check and focused mypy passed.
  Independent shared-contract review returned PASS. `git diff --check`, 7-bit ASCII and local
  Markdown-link validation passed. No Runtime, provider, account or external action was used.
- See the [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 252. M2-T1 Task-resume store bound to Product Runtime resources v3 (2026-11-09)

- Added the fixed `product-task-resumes.sqlite` path and existing-only
  `SQLiteProductTaskResumeStore` handle to Product Runtime resources. Explicit setup initializes the
  file; Runtime open, parent START binding, and child startup never create it. Missing, replaced,
  symlinked, or foreign-format files fail closed.
- Bumped the Product-only canonical fixed-resource digest to format v3 / binding version 3 and
  added the ninth database. Parent metadata binding and child opened-resource validation cover the
  same exact identity before ClaimStart. The Runtime control-store schema and
  EMPTY_OWNER_ONLY/FIXTURE_DISPATCH payload bytes are unchanged.
- Upgrade boundary: a cleanly STOPPED v2 owner can claim a v3 resource digest after explicit resume
  store provisioning. An abandoned v2 owner is refused after provisioning because its retained
  digest does not cover the new database. The original eight-store v2 set must remain available to
  recover or cleanly stop such an owner before provisioning; a v1 owner first completes its earlier
  v1-to-v2 submission-store transition. No digest inference or migration is implemented.
- Verification: 34 Product Runtime resource and command-service tests, 8 targeted v3 resource and
  upgrade tests, and 2 exact non-Product payload-preservation tests passed. Scoped Ruff lint/format,
  mypy on the three changed runtime modules, `git diff --check`, 7-bit ASCII, and local Markdown
  target checks passed. Independent architecture review returned PASS after correcting one stale
  API-proposal status sentence. A broader full resource-factory module run stalled before producing
  a result and was interrupted; it is not claimed as passing. The full repository suite was not run.
  No Runtime owner, provider, model, account, paid action, or external write was used.
- This slice adds no resume HTTP schemas or owner delivery. They remain separate T1 gates, alongside
  cancellation/review persistence, Product UI and end-to-end API delivery.
- See the [Product Runtime resource protocol](PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md),
  [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 248. M2-T1 verified Product Task artifact-byte API implemented (2026-11-09)

- Added `GET /api/v1/product/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}` to
  the explicitly composed Product router. It validates opaque IDs and pinned resources, confirms
  the current Project/Role binding before exact TaskStore lookup, and returns the same sanitized
  no-store not-found response for absent, foreign and fixture Tasks.
- It counts all Task-declared result and validation references before selection and refuses more
  than 128. Only exact declared references qualify. Repeated identical references deduplicate;
  multiple distinct Run scopes sharing one artifact ID produce a sanitized conflict before
  route-level artifact-history or content lookup. An undeclared ID is not-found without those
  route-level lookups. These guarantees begin after TaskStore returns the exact Task head; they do
  not exclude transitive history/content validation reads inside TaskStore.
- Bytes are read only through `read_verified_artifact`, after exact history metadata and a safe MIME
  type are checked. The helper verifies identity, locator, byte count, the 16 MiB hard ceiling and
  SHA-256. Missing, corrupt, mismatched, or oversize content returns sanitized 503 without bytes.
  MIME must be a bounded ASCII type/subtype token; absent metadata defaults to
  `application/octet-stream`. The success response sets Content-Type, Content-Length,
  X-Content-SHA256, Cache-Control no-store, nosniff, and attachment filename headers without a
  locator. Range headers receive the full verified content; no partial response is produced.
- Verification: Product API and selected SQLite artifact-history/storage cases passed 53 tests.
  Scoped Ruff check/format and mypy passed on the API and Product API test module. `git diff
  --check`, 7-bit ASCII, and local Markdown links passed. Direct ASGI tests use in-memory Product
  ports and do not prove SQLite-through-HTTP integration. No full repository suite or live provider
  operation was run. Independent read-only architecture review approved the slice and re-reviewed
  its two nonblocking test/evidence corrections with no blockers.
- Cancellation, review persistence, resume storage/delivery, Product UI, and end-to-end SQLite
  owner delivery remain open. The accepted STOPPED/STOPPING rule is unchanged: submissions and
  future Task-scoped resume requests wait durably for the next START and cannot dispatch in the
  stopping generation.
- See the [Product API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
  [focused Product API tests](../tests/unit/test_product_task_submission_api.py).

## 251. M2-T1 standalone SQLite Task-resume store implemented (2026-11-09)

- Implemented the separate existing-file-only `SQLiteProductTaskResumeStore` with explicit
  initialization, immutable request and claim rows, append-only claim events, bounded Project
  queue scans, request-scoped claim history, and a separate versioned SQLite file format. Request,
  claim, event and delivery projection writes use transaction boundaries and retained digests.
- The claim baseline retains Task and optional Run revisions, ordered Attempt IDs, exact provider
  invocation keys and observed invocation digests. A proven `NO_DISPATCH` leaves the request queued
  for a later claim. `DELIVERED` and `UNRESOLVED` are terminal. Recovery-only `RECOVERING` delivery
  records one direct `DELIVERED/RECOVERY_PARKED` event without fabricating an `ADMITTED` forward
  claim. The store validates caller-supplied facts but does not establish their truth or authorize
  dispatch.
- Queue reads scan at most 256 immutable Project/request index rows before returning a cursor; they
  validate each delivery projection before filtering and may return an empty page with a progressing
  cursor. The Project/sequence covering index avoids an unbounded table scan and temporary sort.
- Verification: 53 focused resume-contract, resume-store and adjacent Product-submission tests
  passed, including concurrent registration, corrupted delivery identity, recovery-only delivery,
  bounded cursor progress, and subprocess exits before/after request, claim, and terminal-event
  commits. Scoped Ruff lint/format and mypy passed. Independent architecture review returned PASS
  after the delivery-projection and recovery-only-transition regressions; the final bounded scan and
  commit-boundary additions were re-reviewed with no blockers. `git diff --check`, 7-bit ASCII and
  local Markdown link checks passed. `uv run --locked` could not fetch `truststore` because network
  DNS is unavailable; checks used the existing Python 3.13.12 project virtualenv with `PYTHONPATH`
  set to the topic worktree's source. The full repository suite was not run. No Runtime, provider,
  model, account or paid operation was used.
- This is standalone offline storage only. Fixed-resource v3 provisioning, API schemas and
  STOPPED/STOPPING owner delivery remain open. The accepted rule still queues submissions and
  Task-scoped resume requests until the next START; neither dispatches in the stopping generation.
- See the [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 253. M2-T1 Product Task resume request API implemented offline (2026-11-09)

- Added the strict `ProductTaskResumeBody` with only `client_request_id` and the protected
  `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/resume` route. It validates the exact
  current Project binding and existing Project-scoped PRODUCT Task before registering canonical
  request JSON in the separate fixed-resource resume store. Missing and fixture Tasks use the same
  not-found response.
- The HTTP 202 no-store response returns the retained Project, Task and request identity, queue
  sequence, current delivery state and timestamp. Exact replay returns the same retained receipt.
  Store and Task read failures are sanitized. The route does not create Task or Run records, read Run
  history, write the submission store, call `ProductRunner.run()` or `recover()`, or dispatch.
- User-approved STOPPED/STOPPING policy is queue-until-next-START. This HTTP slice only records the
  request; owner delivery and its generation admission, Task lock, crash reconciliation and
  STOP/drain behavior remain separate T1 implementation work.
- Verification: all 62 focused Product API and explicit-composition tests passed, including direct
  SQLite-through-HTTP persistence/replay, caller identity scoped independently by Task,
  missing/fixture refusal, strict OpenAPI request and response schemas, sanitized store failure,
  and absence of Run reads and submission writes. Scoped Ruff lint/format and mypy passed on the API
  and test modules. `git diff --check`, 7-bit ASCII and local Markdown-link checks passed.
  Independent API contract review returned PASS, including a response-schema delta re-review with
  no blockers. No Runtime owner, provider, model turn, account or paid operation was used.
- This route does not complete T1 or M2. Resume owner delivery, cancellation/review persistence,
  Product UI, installed API/owner integration, broader recovery acceptance, live-provider
  boundaries and M2 exit remain open.
- See the [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
  [focused API tests](../tests/unit/test_product_task_submission_api.py).

## 254. M2-T1 ProductRunner Task-resume facade implemented offline (2026-11-10)

- Added `ProductRunner.deliver_resume_request` as an isolated core facade. It validates the exact
  queued Product Task request, acquires the ordinary Task lock and one generation process-use
  lease, recovers first, captures the exact post-recovery Task/Run/Attempt/invocation baseline, and
  records bounded claim events inside short admission sections. A READY visit writes ADMITTED
  before calling the internal forward path; RECOVERING records the direct recovery-only delivery
  event. It does not call the public `run()` or `recover()` methods recursively.
- A request with a retained claim is deferred before recovery or dispatch. STOP before ADMITTED
  leaves the request queued without a claim. STOP after the forward visit or an exception after
  ADMITTED leaves the request queued with its retained claim for future reconciliation. This
  facade is not wired into the Runtime owner loop, and prior-claim crash reconciliation remains a
  prerequisite to owner delivery. Do not claim integrated or restart-safe resume delivery yet.
- Verification: the new facade plus focused ProductRunner recovery, owner-seam and process-use-gate
  suites passed 127 tests. The sandboxed async run stalled before the existing `submit` helper
  completed; the same fake-only command passed outside the managed sandbox using the existing
  Python 3.13.12 project virtualenv. Ruff lint/format, focused mypy, `git diff --check`, 7-bit ASCII
  and local Markdown-link validation passed. Independent architecture review approved the facade
  and the four added STOP, exception, terminal-projection and present-invocation regressions. No
  Runtime owner, provider, model turn, account or paid operation was used.
- See the [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
  [focused facade tests](../tests/unit/test_product_runner_resume.py).

## 255. M2-T1 Product Task prior-claim reconciliation implemented offline (2026-11-10)

- Added `ProductRunner.reconcile_resume_claim` as an isolated recovery-only facade. It accepts only
  the exact latest `ADMITTED` claim from the same Runtime ID and a strictly earlier owner generation,
  then acquires the ordinary Task lock and one lifetime process-use lease before fresh recovery.
- After recovery it verifies the retained Task revision, historical Run revision, immutable Task
  inputs, exact Run scope, ordered baseline Attempt prefix, invocation identities and digests, and
  live/projected action facts. It records `NO_DISPATCH` only for evidence-backed absent, PLANNED, or
  runner-generated NOT_STARTED cases; it records `DELIVERED` only for an exact settled new Attempt
  or an unchanged durable no-op. Ambiguous or unavailable evidence remains `UNRESOLVED` when the
  terminal event can be admitted. STOP before event admission leaves the claim `ADMITTED`.
- The reconciler never calls the forward runner path. `NO_DISPATCH` leaves the request queued; a
  distinct later claim may be created on a later owner turn. It does not authorize immediate retry
  in the reconciliation call, does not wire into the Runtime owner loop, and does not complete
  restart-safe or end-to-end resume delivery.
- User-approved STOPPED/STOPPING behavior remains unchanged: new submissions and Task-scoped resume
  requests stay queued until the next START and cannot dispatch in the stopping generation.
- Verification: the resume, recovery, owner-seam and process-use-gate suites passed 142 tests. The
  two schema-valid SQLite Run-revision tampering regressions confirm timestamp-mismatched ordinary
  and NOT_STARTED Attempts remain unresolved. Ruff lint/format, focused mypy, and `git diff --check`
  passed. Independent re-review passed after reproducing and repairing the receipt timestamp gap.
  No owner loop, live provider, model turn, account or paid operation was used.
- See the [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md),
  [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
  [focused reconciliation tests](../tests/unit/test_product_runner_resume.py).

## 256. M2-T1 standalone Product Task cancellation intent storage accepted offline (2026-11-10)

- Source commit: 6ff3deb.
- Added a pure Product cancellation request envelope and an existing-only SQLite intent store.
  The identity is Project, Task and client request ID; exact replay returns the original immutable
  REQUESTED receipt. The store is separate from fixture cancellation storage and has no API route,
  fixed-resource binding, owner delivery, cancellation token or Task outcome authority.
- Requests and the global head commit atomically. The store uses explicit provisioning, immutable
  rows, canonical request digests, bounded Task pages and high-water cursors. Reads validate the
  head and latest row, plus each returned row; they do not scan the full historical chain on every
  call, so corruption in an older unqueried row may remain undetected until read.
- Verification: 16 focused cancellation and format-identity tests and 39 Product contract/resume
  contract tests passed. Scoped Ruff lint and formatting, mypy on the changed contracts/store
  modules, and git diff checks passed. Independent storage review approved the scope and
  implementation. The whole format-identity module and full repository suite were not run. The
  locked uv environment could not download missing packages
  because network DNS was unavailable; checks used the existing Python 3.13.12 environment with
  PYTHONPATH set to this worktree's source. No Runtime owner, provider, model turn, account or paid
  operation was used.
- This does not implement cancellation API/resource integration, owner polling or notification,
  provider cancellation, STOP drain, Task outcome projection, or M2 acceptance. The approved
  STOPPED/STOPPING policy for submissions and Task-scoped resumes remains queue-until-next-START;
  neither dispatches in the stopping generation.
- See the [Product cancellation storage protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 257. M2-T1 Product Task cancellation POST and fixed resource v4 implemented offline (2026-11-10)

- Source commit: 4ef194b.
- Added the protected queue-only cancel POST. It accepts only client_request_id, resolves the exact
  Project-scoped PRODUCT Task, and returns a 202 no-store REQUESTED receipt. Exact retry returns
  the retained receipt. The route does not mutate Task or Run state, dispatch, signal a provider or
  claim cancellation completion.
- Bound the cancellation database as the tenth existing-only Product resource under fixed digest
  v4. Provisioning remains explicit. A cleanly STOPPED v3 owner may start with provisioned v4
  resources; an abandoned or recovery-fenced v3 generation must be handled with the v3
  implementation and original nine-store set before provisioning. No automatic migration or owner
  record rewrite is performed.
- Verification: 77 focused API, resource and format-identity checks passed. Scoped Ruff,
  formatting, mypy, git diff, ASCII and local Markdown-link checks passed. Independent API/resource
  review approved the change. An attempted full mypy run reported 32 errors in the unchanged
  tests/unit/test_product_generation_active_recovery.py; scoped mypy on changed modules passed.
  Full repository and full resource-factory suites were not run. No Runtime owner, provider, model
  turn, account or paid operation was used.
- Owner polling, cancellation delivery, STOP drain and Task outcome projection remain open. The
  accepted STOPPED/STOPPING queue-until-next-START policy for submissions and Task resumes remains
  unchanged; cancellation delivery timing is unspecified by this slice. M2 remains open.
- See the [Product cancellation storage protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md),
  [Product Runtime resource protocol](PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md),
  [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), and
  [M2 T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path).

## 258. M2-P3 lost-acknowledgement proof append retry tested offline (2026-11-10)

- Source commit: 47104ba.
- Extended only the process-use recovery test journal fake with a commit-then-raise
  acknowledgement-loss fault and added a retry regression. The journal retains the exact
  `PROVEN_EMPTY` event before raising. Recovery re-entry uses fresh observation callbacks,
  rechecks the already-proven process use, proves the remaining use, and leaves exactly one proof
  for each process-use ID in both durable histories and append inputs.
- Verification: the focused regression passed 1 test; the full
  `tests/unit/test_codex_process_use_recovery.py` module passed 25 tests. Scoped Ruff lint and
  format checks and `git diff --check` passed.
- This is offline recovery-helper coverage in one test process with a fake journal. It does not
  establish installed-owner process restart after lost acknowledgement, systemd or owner/Task STOP
  behavior, process containment, or full P3 acceptance. No provider, model turn, account or paid
  action was used.
- See [P3 acceptance criteria](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain) and
  [focused recovery test](../tests/unit/test_codex_process_use_recovery.py).

## 259. M2-W2 Developer to Reviewer/Tester workflow proposal reviewed (2026-11-10)

- Source commit: 138e8b5.
- Drafted a bounded W2 workflow contract for the individually approved Reviewer/Tester v1. It
  keeps the user's final review mandatory, proposes at most three completed role verdicts (one
  initial review and two Developer rework returns), and returns the latest result to
  WAITING_FOR_APPROVAL after exhaustion or no changed result. The proposal defines canonical
  request, handoff and report artifacts, an additive cross-Role Step writer with one Run-bundle CAS,
  idempotent replay, exact checkpoint reconciliation, and failure distinctions that preserve
  PRODUCT closure preconditions.
- Independent contract review: APPROVE after two focused revisions. Documentation checks passed:
  7-bit ASCII, local Markdown links, trailing whitespace, and staged diff checks. This was a
  documentation-only slice; no application tests were run.
- At this proposal checkpoint, the round cap and post-REJECT exhaustion behavior were pending
  user decisions; the user approved them later on 2026-11-10, as recorded in section 260. The proposal
  implements nothing and does not register or activate a Role, create a calibration Task, authorize a
  provider, model turn, account action or paid use. P3, R1, T1, per-Role activation, W2 implementation
  and M2 acceptance remain open.
- See the [W2 workflow proposal](M2_REVIEWER_WORKFLOW_PROPOSAL.md), the [M2 delivery plan](M2_DELIVERY_PLAN.md), and [accepted Reviewer/Tester v1](roles/reviewer-tester.md).

## 260. M2-W2 bounded Reviewer/Tester workflow contract approved offline (2026-11-10)

- Proposal source commit: 138e8b5.
- The independently reviewed [W2 workflow contract](M2_REVIEWER_WORKFLOW_PROPOSAL.md) was approved
  by the user. The maximum is three completed Reviewer/Tester verdicts per Task: one initial round
  and at most two Developer rework returns. After the third REJECT or an unchanged result, automatic
  calls stop and the latest result returns to WAITING_FOR_APPROVAL for the user's decision.
- The user's own review remains mandatory after any internal verdict. Reviewer/Tester v1 remains a
  passive source with no catalog entry, activation, permissions or Task workflow.
- This is an accepted contract only. P3, R1, T1, separate Role activation, W2 implementation and M2
  acceptance remain open. No provider, model turn, account operation or paid action was authorized.
- See the [W2 workflow contract](M2_REVIEWER_WORKFLOW_PROPOSAL.md), the [M2 delivery plan](M2_DELIVERY_PLAN.md),
  and [accepted Reviewer/Tester v1](roles/reviewer-tester.md).

## 261. M2-T1 exact-result Product Task review POST implemented offline (2026-11-10)

- Source commit: 573f84e; review edge regressions: 31e2d3f.
- Added `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/review`. Its strict body accepts
  only `APPROVED` or `REJECTED` plus the exact result artifact ID and SHA-256 shown to the user.
  The route derives `operator.local`; it does not accept an actor ID.
- Extended `ProductRunner.record_review` to validate that expected result identity under the
  existing per-Task lock. The stored decision remains bound to the change report's exact workspace
  head. Exact replay finishes fixed-point closure without rereading the workspace head; a changed
  decision or result identity conflicts.
- The route returns a no-store receipt only after the Task review, terminal Task journal, completed
  Run and closure evidence agree on the exact result, digest, and head commit. It does not dispatch.
  Missing and fixture Tasks use the same not-found response, and failures are sanitized.
- Verification: the focused Product Task API suite passed 61 tests. Nine ProductRunner tests
  matching `review` passed against disposable stores and temporary Git workspaces outside the
  managed sandbox because its blocked asyncio worker wakeups stalled those tests. Scoped Ruff lint,
  formatting, and mypy passed for the four changed Python files. A full `mypy src tests` run reports
  32 errors in the unchanged `tests/unit/test_product_generation_active_recovery.py`; no other
  file reports a typing error. Independent source review returned PASS. Its three non-blocking
  coverage notes were addressed by the test-only follow-up, which also returned PASS. `git diff
  --check`, 7-bit ASCII, and new local Markdown link checks passed.
- This implements only the offline review route and its ProductRunner result-identity binding. It
  does not implement Product UI actions, activate a Role, add owner dispatch, or enable a live
  provider. Cancellation delivery, P3/R1/T1 end-to-end acceptance and M2 exit remain open.

## 262. M2-T1 resume request owner-loop delivery integrated offline (2026-11-10)

The Product Runtime owner now checks durable resume requests alongside submissions before scheduler
discovery. Queue priority alternates per owner turn and each queue rotates its starting Project, so
continuous submission traffic cannot permanently starve resume requests. The owner processes at
most one retained request per turn; an idle queue permits checking the other queue and then one
scheduler visit. Queue uncertainty or closed admission fences the turn.

The new resume reconciler reads only one bounded oldest queued request. It validates Project scope
and the retained claim projection, then calls the existing recovery-first ProductRunner facade. A
prior-generation `ADMITTED` claim receives recovery-only reconciliation in its own owner turn. A
later owner turn may create a new claim only after the exact prior claim is durably `NO_DISPATCH`.
Ambiguous or inconsistent claim facts fail closed. Task locking, workspace validation, abandoned
Task recovery, process-use lease retention, and admission-bound claim writes remain owned by the
ProductRunner facade.

Two direct reconciler cases passed, covering a fresh queued delivery and `ADMITTED` recovery followed
by delivery on a later owner turn. Two owner-loop tests passed, covering submission/resume priority
alternation, queue checks before scheduler discovery, and existing Project rotation. Scoped Ruff,
format, and mypy checks passed. The wider combined owner/recovery test command did not return a
reliable result and was stopped; it is not acceptance evidence. The source-external installed-wheel
active-Task test was skipped inside the managed sandbox because it blocks the asyncio socketpair
wakeup, then passed outside the sandbox with `UV_OFFLINE=1` and the local fake AppServer. It seeded a
Task-scoped resume request before START, verified the owner delivered it with exact `ADMITTED` then
`DELIVERED` claim history, observed the Task reach `WAITING_FOR_APPROVAL`, completed STOP/drain, and
recovered a later interrupted generation. No independent implementation review has run. This
offline integration does not close P3 host recovery, R1 profile switching, cancellation delivery,
live Codex use, or full T1 acceptance.
See the [resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md#owner-delivery), the
[M2 delivery plan](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and the
[README status](../README.md).
- See the [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md), the [T1 delivery card](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path),
  and the focused [API tests](../tests/unit/test_product_task_submission_api.py) and
  [ProductRunner tests](../tests/unit/test_product_runner.py).

## 263. M2-T1 resume owner pagination and STOP drain fixes accepted offline (2026-11-10)

The resume owner now retains a Project-scoped queue cursor across bounded storage reads. It reports
`SCANNING` when a page contains no queued request but still has a continuation cursor, and scheduler
discovery remains fenced until the pinned high-water scan completes. A completed scan resets its
cursor so requests registered later are visible. A `NO_DISPATCH` claim stays on the current request
for a later owner turn; settled deliveries and terminal claim reconciliation advance the cursor.

The STOP drain accepts completed `DELIVERED`, `RECOVERY_PARKED`, and `SCANNING` owner-turn results,
so a STOP observed before the owner consumes a completed turn can still be durably confirmed. New
tests cover a queued request behind 256 terminal rows, cursor reset for later requests, retry after
`NO_DISPATCH`, scheduler fencing during incomplete scanning, and STOP after each successful delivery
outcome.

The repair passed independent review with no findings. Seven focused owner/reconciler tests and the
SQLite resume storage plus reconciler suites (28 tests) passed. Full Ruff lint and format checks
passed across 437 files; targeted mypy passed for the four changed Python files; `git diff --check`
and ASCII checks passed. The updated installed-wheel owner regression skipped in the managed
sandbox at its socketpair guard. The broader `test_product_runner_resume.py` run was stopped after
its first forward-delivery test remained in the event-loop selector for over 30 seconds; this is not
acceptance evidence. Full `mypy src tests` reported 32 errors in the untouched
`tests/unit/test_product_generation_active_recovery.py`; targeted mypy for this repair passed.

This closes the bounded-queue and settled-STOP/drain defects in the offline resume owner integration.
It does not establish the post-repair installed-wheel host run, P3 host recovery, live Codex use,
cancellation delivery, Product UI review actions, or full T1/M2 acceptance. See the
[resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md), [M2 delivery plan](M2_DELIVERY_PLAN.md),
and [README status](../README.md).

## 264. M2-T1 Product Task cancellation owner delivery implemented offline (2026-11-10)

- Source commit: 271ea72.

The active Product Runtime owner now scans retained Project cancellation requests in bounded,
coordinated sweeps and performs at most one cancellation mutation per owner turn. It monitors exact
scheduler and resume Task visits, signals cancellation separately from Runtime STOP, and waits for
visit cleanup before applying the retained request under the Task lock and process-use lease. STOP
closes short write admission; requests seen during STOPPED or STOPPING remain for the next START.

ProductRunner derives terminal Task outcomes from Task, Run, Attempt, invocation, action, review,
and closure journals. It retires only pre-invocation Attempts with proven NOT_STARTED evidence,
preserves settled Attempts, synchronizes retained action rows before projection, and parks unknown
effects without claiming cancellation. A stored review decision keeps precedence. If cancellation
interrupts a resume visit, the same-generation claim is completed only after terminal closure is
verified; exact already-completed claims are observed idempotently. Multi-Project sweep completion
is coordinated so one finished cursor cannot cause perpetual `SCANNING` or starve scheduler turns.

Independent review approved the implementation after reproducing and closing terminal-request
starvation, active resume cancellation, late claim completion, cancellation admission races, action
journal projection, retained review recovery, and STOP write cuts. The cancellation storage,
delivery, and resume reconciler suites passed 34 focused tests. Scoped Ruff lint and format, mypy
for the ten changed Python/test files, and `git diff --check` passed. The full repository suite and
source-external installed-wheel owner regression were not run. Tests used disposable SQLite state
and a scripted local provider; no live provider, model turn, account operation, or paid action ran.

This closes the offline cancellation owner delivery and journal-derived outcome slice only. The
queue-only cancellation HTTP route still records intent; the owner later delivers it. Product UI
review actions, complete end-to-end API acceptance, P3 host recovery, live Codex use, provider
containment, and full T1/M2 acceptance remain open. See the
[cancellation protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md),
[M2 delivery plan](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path), and
[README status](../README.md).

## 265. M2-T1 active owner cancellation interrupts installed fake Codex turn offline (2026-11-10)

- Source commit: 3ab3f38.

The user selected active Task interruption and visit drain. Requests received while the Runtime is
STOPPED or STOPPING remain retained until the next START. A source-external installed-wheel
regression uses the private `ProductOfflineComposition` with an exact test-only fake AppServer
wrapper that holds a turn until the owner sends `turn/interrupt`. It confirms CANCELLED Task, Run and
Attempt records and a terminal invocation receipt with `process_terminated=true`, then verifies a
successful owner STOP. Outcome assertions use retained Task, execution and invocation journals.

The fixture wrapper opens only through the exact offline composition allowlist and the blocked turn
wait is released by `turn/interrupt`; owner teardown bounds a failed test. A FIFO validation check
confirms wrapper inspection refuses a nonregular path without blocking. Ruff lint/format, targeted
mypy, the 10-test offline composition module and the installed-wheel active cancellation test passed.
An offline wheel build also succeeded. Independent review approved the cancellation and wrapper
changes. No real Codex process, systemd/cgroup containment, live account, model turn, or paid action
was used. The process-use rows remain `OBSERVED`; this is not `PROVEN_EMPTY` evidence.

This supplies one offline active-cancellation scenario for T1 and partial cancellation evidence for
P3. It does not close the full P3 crash/refusal/cancellation matrix, host process-containment or
recovery acceptance, end-to-end Product API acceptance, Product UI, or full T1/M2. See the
[Product cancellation protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md),
[P3 delivery card](M2_DELIVERY_PLAN.md#m2-p3-accept-installed-process-recovery-and-stopdrain),
and [README status](../README.md).

## 266. M2-R1 installed-wheel fake-owner quota profile switch offline (2026-11-10)

- Source commit: `f048efc`.

A source-external installed-wheel test uses the private `ProductOfflineComposition` and an exact
fake AppServer wrapper mode. The first fixed profile reports `usageLimitExceeded` after writing a
checkpoint in the Task workspace. The same owner continues from that checkpoint with a second
profile bound to a distinct account hash and a fresh provider thread. The second request includes
the bounded workspace diff and prior final message, writes a fixed result file, and reaches
`WAITING_FOR_APPROVAL`. The test then verifies a successful STOP, child exit code 0 and owner-lock
release from the retained Runtime control result.

The fixture retains the Task workspace supplied by `thread/start`; `turn/start` must use that
retained workspace, so the checkpoint cannot be misplaced under the profile home. Wrapper bytes
remain a fixed code-owned mode with no caller-supplied scenario path, and combined cancellation and
profile-switch modes are rejected. The offline composition suite passed 11 tests. A source-external
wheel build succeeded, Ruff lint/format passed, and the installed-wheel owner regression passed 1
test. The test ran only a local fake AppServer with disposable state; it did not use live Codex,
account or model access, paid actions, or external writes.

This proves one owner-driven quota-triggered profile switch after checkpoint creation. It does not
prove due quota-wait delivery, crash/restart continuation, revocation and changed-pin refusal, the
full R1 matrix, production provider behavior, P3 process containment or emptiness, or M2 acceptance.
See the [M2-R1 delivery card](M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch)
and [README status](../README.md).

## 267. M2-R1 due quota wait rechecked by installed fake owner offline (2026-11-10)

- Source commit: `04ece2b`.

A source-external installed-wheel test runs the fixed Product owner composition with a test-only
Codex AppServer wrapper. The selected Codex profile initially reports `rate_limit_reached`; the
owner records the Task as `WAITING_FOR_QUOTA` and retains a due-check record without creating a Run
Step, Attempt or provider invocation. After the test writes a fixed profile-local release marker, it
advances the durable wait record to a due timestamp. The owner performs a fresh quota observation,
records the resulting available marker, and only then dispatches `turn/start`. The exact Task reaches
`WAITING_FOR_APPROVAL` with one successful Attempt and a retained invocation on `profile.codex`.
The owner then completes STOP with exit code 0 and releases its lock.

The test's immutable Task snapshot contains only the Codex Agent, while the live Project definition
retains the required offline fixture Agent so the Product resource factory can reopen the fixed
composition. The fake fixture refuses `turn/start` unless a fresh available observation occurred.
Its wrapper mode is an exact allowlisted code-owned body; marker names and payloads are fixed and
opened without following symlinks. The composition test suite passed 12 tests. The installed-wheel
profile-switch and due-wait owner tests each passed 1 test, the source-external wheel build passed,
scoped Ruff lint/format and mypy for four changed Python/test files passed, and `git diff --check`
passed. Independent read-only review passed with no actionable findings. The test advances the
durable due index itself rather than waiting for a live reset hint. No live Codex, account or model
access, paid action or external write was used.

This proves one offline owner due-wait delivery path after fresh availability. It does not prove
wall-clock reset timing, failed/stale observations, crash/restart, profile revocation or settings
change, duplicate/no-eligible buckets, P3 containment or emptiness, the full R1 matrix, or M2
acceptance. See the [M2-R1 delivery card](M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch)
and [README status](../README.md).

## 268. M2-U1 static design accepted by the user (2026-11-10)

The user accepted the static M2 UI proposal, including page grouping and navigation, overview,
account and Task states, the separate Runtime controls, and the disabled credit control. See the
[accepted design](ui-review/m2-proposal/README.md). This decision accepts the visual proposal; it
is not evidence of working product controls or of completed accessibility, responsive, or integrated
workflow checks. M2-U2 and M2-U3, their dependencies, and M2 acceptance remain open.

## 269. M2-R1 quota wait owner recovery tested offline (2026-11-10)

Source commit: `1ca1041`.

The installed-wheel fake-owner due-wait regression now retains its original same-generation case
and adds a case that terminates generation 1 after the exact Task reaches `WAITING_FOR_QUOTA`,
waits for owner death and lock release, and starts generation 2 through recovery. The Task remains
waiting with the original Run and no Step, Attempt, or invocation before the disposable profile
is released. After the test makes the wait due, the fixed fake AppServer requires a fresh available
quota observation before a turn starts. The test verifies one successful Attempt, its invocation,
the result, and clean STOP with owner lock release.

Both cases passed in a source-external Python 3.13.12 installed-wheel environment: `2 passed,
25 deselected`. Scoped Ruff lint and format checks and `git diff --check` passed. Independent review
approved the test against this evidence. Earlier attempts timed out during initial owner START;
diagnostic stack samples showed ongoing capsule loading and physical identity hashing, and the
subsequent uninstrumented run passed. This is a host timing limitation of the observed runs, not a
claim that the startup deadline is always sufficient. No live provider, credentials, account, model
turn, or paid action was used. This covers one offline recovery case only; P3 OS containment, the
remaining R1 failure matrix, live admission, and M2 acceptance remain open. See the
[M2-R1 delivery card](M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch).

## 270. M2-R1 shared account quota refusal tested offline (2026-11-10)

Source commit: `8622f80`.

The installed-wheel fake-owner profile-switch regression now covers both distinct account hashes
and two configured profile IDs with the same account hash. In the shared-account case, the first
fake Codex turn returns `VERIFIED_QUOTA` after a workspace checkpoint. The owner records
`WAITING_FOR_QUOTA` and a future wait check with one failed Attempt and invocation; the Step stays
open, and there is no secondary Step, invocation, or result. STOP succeeds and releases the owner
lock. The distinct-account case still switches and reaches user review. The Task snapshot contains
only the two Codex Agents; the current Project retains its required offline fixture Agent.

The source-external Python 3.13.12 installed-wheel run passed both cases: `2 passed, 26 deselected`.
Scoped Ruff lint/format, `py_compile`, and `git diff --check` passed. Independent review approved the
final test and its bounded identical START observation, which verifies the original child remains
live and no retry spawns another child. The fixture reports available quota on later observations,
so this case does not establish later due-wait behavior. Earlier failed probes exposed a test
configuration issue: including the unrelated fake Agent in the Task snapshot produced an unresolved
quota observation; omitting it from the current Project prevented offline owner startup. Both were
corrected in the fixture setup. No live provider, credentials, account, model turn, or paid action
was used. Observed-only account identity, P3 process containment, the remaining R1 failure matrix,
live admission, and M2 acceptance remain open. See the
[M2-R1 delivery card](M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch).

## 271. M2-R1 RUNNING observation retry gap (2026-11-10)

An offline fake-owner probe using the earlier shared-account test setup included an additional fake
Agent in the Task snapshot. After the primary Codex Attempt returned `VERIFIED_QUOTA`, the runner
excluded that profile and its shared account in the same visit. Observation of the extra candidate
failed, yielding `OBSERVATION_FAILED` with the Task still RUNNING. A later owner visit planned a
second Attempt on the original profile after the fake quota observer returned AVAILABLE. The
captured second Attempt was PENDING without an invocation; the probe does not establish that a
second provider turn occurred. Diagnostic tracing in a disposable installed-wheel copy confirmed
the first visit had `fresh=True`, excluded the original profile, and returned observation failure;
the next visit had `fresh=False` and selected the original profile. The extra fake Agent was removed
from the accepted shared-account test because it does not belong in that Task snapshot; this does
not resolve the separate scheduler risk.

The existing observation-retry contract and implementation cover Tasks already in
`WAITING_FOR_QUOTA`, not RUNNING Tasks. The owner scheduler can rediscover RUNNING Tasks, while
`fresh_failure` is held only for one runner call. A replacement protocol must distinguish unknown
observation from confirmed exhaustion, bound automatic retries across restart, and reconcile the
exact failed Attempt, account identity, live restrictions, cancellation, and separate durable writes
before granting another dispatch. Explicit resume and missing or malformed retry evidence also need
specified behavior. This issue remains open; R1 and M2 cannot be accepted on the existing evidence.
No live provider, credentials, account, model turn, or paid action was used. See the
[existing quota-wait protocol](QUOTA_WAIT_RECONCILIATION_PROTOCOL.md) and
[M2-R1 delivery card](M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch).

## 272. M2-R1 RUNNING observation retry protocol direction reviewed (2026-11-10)

The [proposed protocol](M2_RUNNING_QUOTA_OBSERVATION_PROTOCOL.md) describes durable per-Run
observation rounds, recovery-first inclusive owner discovery, account identity binding through the
provider launch boundary, and distinct automatic and explicit quota-wait resume contexts. It keeps
unknown observations separate from confirmed exhaustion and specifies crash and lost-acknowledgment
checks. Independent review approved the bounded direction after resolving issues in Run marker
bootstrap, open-Attempt discovery, child identity checks, and existing quota-wait semantics.

This is design evidence only. Exact AccountBinding and ExecutionStore compatibility contracts,
provider identity enforcement, implementation and the fake-owner failure matrix remain open. The
current adapter does not provide the proposed account binding, and the current RUNNING retry gap
remains unfixed. No provider, account, credential, model or paid action was used.

## 273. M2-R1 Attempt account-binding design reviewed (2026-11-10)

The [Attempt account-binding design](M2_ATTEMPT_ACCOUNT_BINDING_PROTOCOL.md) passed independent
review. It specifies immutable, Attempt-scoped selector evidence, explicit Catalog and observed
identity handling, exact initial Run CAS/readback, refusal on mismatch, and a bounded quota-evidence
allowlist. The proposed storage change requires a separately reviewed clean-stop ExecutionStore v2
migration and fixed-resource upgrade; it does not rewrite historical receipts or infer old account
identity. Child-side current-account enforcement is also a separate unsupported gate.

This is a design prerequisite only. No AccountBinding field, migration, provider enforcement,
RUNNING retry fix, or live provider support is implemented by this document. No provider, account,
credential, model or paid action was used. M2-R1 and M2 remain open.

## 274. M2-R1 standalone Attempt account-binding model (2026-11-10)

Source commit: `e87722e`.

The standalone `AttemptAccountBinding` model validates the reviewed evidence shape, bucket and
identity-status consistency, allowed quota provenance, digest syntax, timestamps and immutability.
It uses the existing RunScope and suppresses account hashes from its representation. The model is
not exported from the package root or attached to `AttemptRecord`, selection, storage, or dispatch.
Checking equality with the enclosing Attempt, snapshot and Run is a later integration requirement.
Existing Attempt serialization is unchanged.

The 22 focused tests passed; scoped Ruff lint/format, focused mypy, ASCII and diff checks passed.
Independent review approved the pure model and reran the focused tests and scoped lint/format.
This does not implement ExecutionStore migration, account capture, provider-boundary identity
checks, RUNNING retry scheduling, or M2-R1 acceptance. No live provider, account, credential,
model or paid action was used. See the [binding design](M2_ATTEMPT_ACCOUNT_BINDING_PROTOCOL.md).

## 275. M2 ExecutionStore v2 migration direction reviewed (2026-11-10)

The [ExecutionStore migration direction](M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md) passed
independent review after adding durable maintenance fencing, validation under the write transaction,
a persistent authenticated baseline and deployment ordering. It proposes preserving v1 request
and receipt bytes and changing only SQLite version markers. The current fixed-resource digest pins
resource identities, not the ExecutionStore schema version; resource preflight checks that version
separately. The earlier binding design's contrary digest claim is corrected.

This is a design direction only. The maintenance authority, cross-process writer/deployment fence,
durable baseline, migration, v2 storage, legacy Run reconciliation and provider enforcement remain
unimplemented and separately gated. No migration, provider, account, credential, model or paid
operation was run. M2-R1 and M2 remain open.

## 276. M2 ExecutionStore post-lock format check (2026-11-10)

Source commit: `394efda`.

The v1 SQLiteExecutionStore writer now rechecks application ID, user version and exact format
metadata after `BEGIN IMMEDIATE` and before yielding the write connection. An incompatible change
between connection preflight and lock acquisition refuses and rolls back before receipt or head
writes. A foreign application/version is refused before querying its metadata schema. This does not
change the v1 format or implement migration.

The 24 focused store tests passed, including deterministic two-connection races for version,
metadata-only, and foreign-schema changes. Scoped Ruff lint/format, focused mypy and diff checks
passed. Independent review approved the change and reran the store tests and scoped lint/format.
The maintenance fence, old-binary deployment controls, durable migration baseline and v2 migration
remain open. No live provider, account, credential, model, or paid action was used. See the
[migration direction](M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md).

## 277. M2-R1 Attempt account-binding context validation (2026-11-10)

Source commit: `a27c826`.

A pure validator now compares the standalone account binding with the exact Run scope, Attempt,
Step, Agent, Profile and immutable snapshot, including the existing snapshot digest and pinned
shared-quota claim. It returns no execution permission and does not inspect live Catalog state or
provider identity. Malformed constructed models receive a generic error without serializer
warnings exposing account data. The existing snapshot hash implementation moved to a contracts
helper; the prior `state.product_catalog.snapshot_sha256` import and hash bytes remain compatible.
No Attempt or ExecutionStore format was changed.

The 88 focused binding, snapshot and Catalog tests passed. Scoped Ruff lint/format, mypy and diff
checks passed; independent review approved the implementation after a warning-leak regression was
fixed. Selection capture, durable binding, migration, provider-boundary checks, retry scheduling
and M2 acceptance remain open. No live provider, account, credential, model or paid action was used.

## 278. M2 maintenance authority direction reviewed (2026-11-10)

The [maintenance authority direction](M2_MAINTENANCE_AUTHORITY_PROTOCOL.md) passed independent
review as a gated design. It specifies durable admission state, fresh authenticated authority
responses, bounded leases and drain epochs, and a required OS boundary against untrusted same-UID
access. It treats a one-shot manager integration and a separate broker as conditional options; no
always-on privileged service is selected. Abandoned owner recovery must finish before maintenance
closes admission, and ambiguous drain remains fenced for separate reconciliation.

No maintenance authority, cross-process gate, deployment fence, authenticated baseline, OS
containment proof or migration was implemented or exercised. The current local shared-user setup
cannot be assumed to satisfy the required boundary. M2-R1, live admission and M2 remain open. No
provider, account, credential, model or paid action was used.

## 279. M2-T1 Product Project discovery API (2026-11-10)

Source commit: `e326df7`.

The protected `GET /api/v1/product/projects` route lists only the unique bound Product Project IDs,
names and current configuration revisions, sorted by ID. It checks each bound Role is enabled,
validates the exact stored revision and revalidates Product resources after reading. Missing,
inconsistent or unreadable configuration fails closed with a sanitized no-store 503. Project reads
are separate and do not claim an atomic cross-Project snapshot. The route neither creates resources
nor starts Runtime or grants submission or dispatch authority. An unconfigured Product service
retains its existing 503 response.

The 69 focused API tests passed; scoped Ruff lint/format, mypy and diff checks passed. Independent
review approved the change and reran the focused API tests and scoped lint/format. Product UI and
full T1/M2 acceptance remain open. No provider, account, credential, model or paid action was used.
See the [Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md).

## 280. M2 Product Task read-only UI (2026-11-11)

Source commit: `8cd516d`.

The existing shell now supports read-only Product Project selection, paged Task lists and exact Task
and Run detail through the Product API. `/ui/?mode=product` selects Product explicitly; otherwise a
configured fixture is used first and Product discovery is attempted when no fixture is configured.
A failed Product read remains an error, not an empty list or fixture substitution. Queued requests
without a Task are identified as absent from the list. Artifact entries are metadata only, not a
claim that bytes were verified. Task creation, cancellation, resume, review, Runtime controls and
provider operations are not implemented in this Product view.

The 31 focused shell tests passed, along with JavaScript syntax, scoped Ruff/format and diff checks.
Independent review approved after fixing a stale pagination cursor and keyboard-focus handling.
Headless browser checks with a disposable local mock verified Project selection, list refresh, Task
detail, failed-page retry and previous navigation, stale Project response isolation, focus during
loading and error, light/dark themes and a 390-pixel viewport without horizontal overflow. Those
browser mocks do not establish backend or installed-owner behavior. Product workflow/UI acceptance,
P3, R1, live admission and M2 remain open. No live provider, account, credential, model or paid
action was used.

## 281. M2 Product Task submission UI (2026-11-11)

Source commit: `ff9e6aa`.

The Product Task view can queue a request with the selected Project revision, goal, acceptance
criteria and optional constraints. The UI stores the exact request and a securely generated client
request ID in tab session storage before POST, verifies storage readback, and retries the same bytes
and ID after an uncertain outcome or reload. If tab storage or secure ID generation is unavailable,
new submission is refused. An explicit local discard warns that the original request may still be
queued and a new request may duplicate it. A validated receipt reports queue delivery, not Task
execution. Requests without a Task record remain absent from the current Task list. A saved request
for another Project does not expose its goal or Task reference in the current Project view.

The 38 focused shell tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review approved the change after fixing validation-before-storage and contextual notice
issues. Headless browser checks with a disposable mock verified response loss, exact retry across
reload, Project isolation, pre-send storage failure, post-receipt storage failure, write headers,
light/dark themes and a narrow viewport. Browser mocks do not establish backend or owner behavior.
Resume, cancellation, review and Runtime controls are still absent from the Product UI. P3, R1,
live admission and M2 acceptance remain open. No live provider, account, credential, model or paid
action was used.

## 282. M2 Product Task cancellation UI (2026-11-11)

Source commit: `5a743fc`.

Product Task details can now queue a cancellation request for the exact selected nonterminal Task.
The UI retains and verifies an independent tab-scoped request identity before POST, retries the same
path and body after an uncertain response or reload, and matches the durable `REQUESTED` receipt to
the Project, Task and request. The receipt reports intent only; current Task state continues to come
from the detail API. A pending exact retry remains available when detail reads fail, but a new
cancellation is disabled without a current matching detail. Other Task/Project contexts do not show
the saved request's details. An explicit local discard does not withdraw the original request.

The 44 focused shell tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review approved the change after copy and retry-visibility fixes. Headless browser tests
with disposable mocks verified lost-response retry across reload, unchanged Task state after the
receipt, retry while detail returns 503, and dark narrow-layout behavior. Those mocks do not establish
backend cancellation, process termination or installed-owner behavior. Product resume, review and
Runtime controls, P3, R1, live admission and M2 acceptance remain open. No live provider, account,
credential, model or paid action was used.

## 283. M2 Product Task resume UI (2026-11-11)

Source commit: `fabb244`.

Product Task details can queue a resume request for an eligible Task with a fresh matching detail.
The UI saves and verifies an independent tab-scoped request identity before POST and retries the
exact path and body after a lost response or reload, including when detail reads fail. QUEUED can
be checked by exact replay; UNRESOLVED prevents blind retry or a new request. DELIVERED describes
request delivery, not a Task outcome. A validated receipt remains authoritative in memory if its
storage update fails; after reload the previous saved identity can be replayed. Other Task and
Project contexts do not reveal the saved request details. A pending local discard warns that the
original request may still be retained. Requests received while Runtime is stopped or stopping wait
until the next START.

The 50 focused shell tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review approved the change and exercised pending and queued transitions to delivered
and unresolved receipts with failed storage writes. A headless browser with a disposable mock
verified lost-response exact retry across reload while detail returned 503, and a dark 390-pixel
viewport had no horizontal overflow. The mock does not establish backend or installed-owner
behavior. Product review and Runtime controls, P3, R1, live admission and M2 acceptance remain open.
No live provider, account, credential, model or paid action was used.

## 284. M2 Product artifact download UI (2026-11-11)

Source commit: `2fd68f3`.

Product Task details now show artifact IDs and recorded SHA-256 values and offer an exact-scoped
attachment link for eligible metadata. The existing server endpoint checks recorded history, size
and digest before returning bytes; metadata alone is not byte verification. Invalid metadata, files
over the 16 MiB endpoint limit, and an artifact ID declared across Runs do not receive an active
download link. Downloads open separately from the Task view. This generic attachment interface does
not select a review target, present the result report, or authorize a review decision.

The 52 focused UI tests and 22 artifact API tests passed; JavaScript syntax, scoped Ruff/format and
diff checks passed. Independent review approved and exercised valid, ambiguous and malformed
metadata. A headless browser with disposable mock responses verified exact-scoped GET navigation,
ambiguous-ID refusal and a dark 390-pixel viewport without horizontal overflow. Browser mocks do
not prove backend byte verification; the separate API tests exercise that server boundary. Product
review and Runtime controls, P3, R1, live admission and M2 acceptance remain open. No live provider,
account, credential, model or paid action was used.

## 285. M2 Product review target metadata (2026-11-11)

Source commit: `dd46a80`.

Product Task detail now exposes `review_target` as metadata for the last declared result selected
by the existing first-review path. It is present only while an unreviewed Task waits for approval,
its result belongs to the exact current Run, and its ID is unambiguous across declared Runs. Its
Run, artifact ID, SHA-256, size and media type come from the exact validated artifact record. A
missing or inconsistent declared history retains the existing fail-closed response. Other states,
a retained decision and ambiguous or foreign-Run targets yield null.

This is a read snapshot, not byte verification, current workspace-head evidence or authorization.
The review POST still checks the selected result and live head under the Task lock. Exact replay of
a retained decision remains available when the target is null. No UI review action or report viewer
is added. The 78 focused API tests passed, including selection, ambiguous and retained cases, stale
target refusal and exact replay. Independent review reran the tests and approved. Scoped Ruff/format,
mypy and diff checks passed. M2, complete T1, P3, R1 and live admission remain open. No live provider,
account, credential, model or paid action was used.

## 286. M2 Product review report read API (2026-11-11)

Source commit: `b6be8f1`.

A protected `GET /api/v1/product/projects/{project_id}/tasks/{task_id}/review-report` now reads the
canonical published change report for the exact current review target. Required Run, artifact and
SHA-256 selectors must match the candidate before content is read. The route rejects unknown or
duplicate selectors, verifies recorded bytes and directly compares their size and digest with the
captured target, then decodes the existing canonical report format and checks Project/Task scope.
It rechecks the target, Task journal revision and resources before returning no-store structured
metadata and report fields. Stale targets conflict; missing, corrupt or inconsistent evidence fails
closed without returning content. Report size is bounded to 1 MiB.

The report describes a published commit and diff statistics, not current workspace HEAD, complete
file diffs, correctness or continued review eligibility. Review POST remains authoritative under the
Task lock. The 99 focused API tests passed; a strengthened same-length substitution regression also
passed separately. Scoped Ruff/format, mypy and diff checks passed. Independent review identified an
inconsistent-history substitution gap; direct byte binding closed it, and review approved after
rerunning the suite. This is an offline API slice, not a UI viewer or review action. M2, complete T1,
P3, R1 and live admission remain open. No live provider, account, credential, model or paid action was
used.

## 287. M2 Product review report viewer (2026-11-11)

Source commit: `1e053e0`.

Product Task details can display the server-verified published change report on explicit request for
the exact current review target. The view shows the branch, base and published result commits, diff
statistics and final message as text. It does not interpret report content as HTML or claim that
the result is correct, contains a full diff, or matches the current workspace HEAD. The client
validates target and report identity and fields, and discards late responses after navigation,
Project changes or detail refresh. A changed target or invalid response offers a detail refresh.
The viewer does not submit a review decision or start Runtime.

The 57 focused UI tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review exercised exact response acceptance, duplicate-click suppression and stale
response invalidation. Headless browser checks using disposable mocks covered explicit scoped read,
safe text rendering, navigation away and back while a response was pending, keyboard activation,
changed-target and invalid-response recovery, and a dark 390-pixel viewport without horizontal
overflow. Browser mocks do not establish live provider or end-to-end behavior. M2, complete T1, P3,
R1 and live admission remain open. No live provider, account, credential, model or paid action was
used.

## 288. M2 Product review decision UI (2026-11-11)

Source commit: `8d086ca`.

Product Task details can explicitly approve or reject the exact published report after it is opened
for the current matching review target. Rejection closes the Task as FAILED and does not request
rework. The UI retains and verifies a separate tab-scoped decision record and exact POST body before
sending. A lost or invalid response can be retried explicitly with the same body after reload, even
when Task details are unavailable or the Task is terminal. It does not create a client request ID,
automatically retry, or infer closure from an error.

A successful receipt is matched to Project, Task, Run, decision, artifact, digest, published commit,
actor and expected terminal state. The receipt reports server-verified closure; the separate Task
detail is not changed optimistically. If saving confirmation fails, the verified receipt remains
authoritative in memory and can be saved again. Other Task and Project contexts hide its details.
Explicit local discard warns that a retained decision is not reversed.

The 62 focused UI tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review exercised exact replay, storage failure and recovery, confirmed-receipt retention
and independent operation storage. Headless browser tests with disposable mocks covered lost-response
retry across reload with failed detail, verified closure, keyboard rejection, FAILED receipt, opposite
decision suppression and a dark 390-pixel viewport without horizontal overflow. These mocks do not
establish backend or live-owner behavior. Complete T1, P3, R1, live admission and M2 remain open. No
live provider, account, credential, model or paid action was used.

## 289. M2 Product Runtime journal status API (2026-11-11)

Source commit: `3bf9dc7`.

The protected `GET /api/v1/product/runtime/status` reads the existing Product Runtime control
journal through the same command service already opened by Product API composition. It returns
only the bound Runtime ID, server read time, journal revision, last generation, recovery-only flag,
and nullable recorded owner state, generation and lifecycle timestamps. A null owner remains null;
no STOPPED state is inferred. Existing resources are revalidated around the read, and invalid,
missing, mismatched or unavailable state fails closed with a sanitized no-store response.

The read time is not a heartbeat. Recorded lifecycle state can be stale relative to the OS process;
the route does not inspect process liveness, locks, containment, readiness or dispatch safety, and it
does not register commands or create resources. It omits process identity, tokens, paths, digests and
raw reasons. The Product UI does not yet display this status. The 126 focused API and composition
tests passed; scoped Ruff/format, mypy and diff checks passed. Independent production review approved
and separately ran the same focused tests. M2, P3, R1 and live admission remain open. No live
provider, account, credential, model or paid action was used.

## 290. M2 Product Runtime journal status UI (2026-11-11)

Source commit: `c901d8f`.

The Product view now has a separate Runtime page showing the existing journal status on entry or
manual refresh. It displays the recorded owner state and lifecycle times, Runtime ID, journal read
time and revision, generation and recovery-only flag. A missing owner is shown as no recorded owner;
a failed read does not infer STOPPED. The page explains that read time is not a heartbeat and the
recorded state may differ from the current process. Start and Stop remain disabled. Fixture mode
never substitutes its observations, and Product status is global rather than Project-scoped. Late
responses after navigation are discarded. A mobile sidebar close control now returns focus to its
menu trigger.

The 68 focused UI tests passed; JavaScript syntax, scoped Ruff/format and diff checks passed.
Independent review exercised rapid navigation with late success/error, same-page Project selection,
fixture separation and mobile close-control semantics. Headless browser tests with disposable mocks
covered Runtime read, unavailable and null-owner states, Project changes, keyboard refresh, mobile
menu close/focus and a dark 390-pixel viewport without horizontal overflow. Browser mocks do not
establish OS process or live-owner behavior. M2, P3, R1 and live admission remain open. No live
provider, account, credential, model or paid action was used.

## 291. M2-R1 Attempt history authority gap (2026-11-11)

Independent source review and a disposable model/preservation probe found that an
`ExecutionBundle` can satisfy current validation with Attempt tuples reordered, and that the SQLite
ExecutionStore preservation validator does not reject removal of a prior Attempt. Runner helpers
normally append Attempts, but that convention is not a durable contract for every valid history.
A missing or unsettled invocation also falls through `failure_class()` to PROVIDER and cannot
establish a settled failure.

The proposed no-migration tail-based quota containment was not implemented: it could miss a newer
quota failure, while a blanket scan of retained older failures could block legitimate quota-wait
resume and provider-retry flows. The exact-revision history interface currently reloads the full Run
history for each lookup; a naive unbounded scan would also burden owner visits and STOP. A bounded,
independently reviewed history-authority and invocation-settlement contract is required before
relying on these facts for automatic failover. This does not establish an authenticated historical
baseline, migration or a fix for the R1 defect. The live-use restriction remains.

This was a read-only source review and disposable local probe, not an application acceptance test.
No provider, account, credential, model or paid action was used.

## 292. M2 ExecutionStore Step and Attempt history guard (2026-11-11)

`SQLiteExecutionStore` now checks each successor Run revision against its predecessor. Step and
Attempt records retain ordered prefixes and immutable identities; known timestamps and
reconciliation evidence cannot be erased or rewritten. Step and Attempt lifecycle changes are
bounded, terminal records are frozen, and the existing final-Step cancellation transition remains
available for an open PRODUCT Run after its Attempts settle. Each successor revision may append at
most one Step and one Attempt. Attempts target the final nonterminal Step with consecutive per-Step
numbers, and new Steps require prior Steps and Attempts to be settled. Step/Run `COMPLETED` states
and Attempt `SUCCEEDED` outcomes use separate terminal rules.

The guard applies to writes and history loads. It does not validate the initial receipt against a
prior baseline; a first bundle may contain any locally valid Step/Attempt tuple. Existing chains
that violate the new successor rules now fail closed during reads, without automatic repair or
migration. A coordinated raw database rewrite is not authenticated. Invocation settlement, account
binding, observation retry scheduling, retry-round authority and automatic failover remain open, so
this is a storage-consistency prerequisite only and does not close M2-R1 or M2.

The three focused suites passed: SQLite ExecutionStore (41 tests), Product projection (59 tests),
and ProductRunner resume (26 tests). Scoped Ruff lint/format, scoped mypy for the five changed Python
files, and `git diff --check` passed. Full `uv run --locked mypy src tests` reported 34 errors in
three untouched test files: `test_product_process_controller_recovery.py`,
`test_product_generation_active_recovery.py`, and `test_ui_shell.py`. Independent review approved the
storage-history consistency boundary and verified the final not-started tamper regression. No live
provider, account, credential, model or paid action was used.

## 293. M2-P3 installed child Task-page failure fences recovery (2026-11-11)

The new installed-wheel regression starts from a generation 1 owner in `RECOVERY_REQUIRED` and
creates a real Product Task with its initial empty Run. A separate fixed-fake recovery START launches
the locked installed wheel. A test-only child wrapper preserves isolated `-I` launch arguments and
the controller's empty environment, then patches `SQLiteTaskStore.list_project_tasks` to fail before
the real owner entrypoint performs the recovery Task scan. The marker confirms the exception came
from the installed child.

The recovery START remains PENDING; the owner remains `RECOVERY_REQUIRED`, process observation is
ABSENT, and the Runtime lock is AVAILABLE. The Task and Run remain equal to their pre-recovery
records, the Run has no Attempts, and the Task, Execution and Invocation SQLite database bytes are
unchanged. The focused test passed 1 test; scoped Ruff, format and `git diff --check` passed.
Independent review approved the test-only failure injection and durable assertions. Scoped mypy
still reports the existing nullability diagnostic in unchanged code at
`tests/unit/test_product_process_controller_recovery.py:1529`.

This covers failure on the first Task page with empty Attempt history. It does not cover a later-page
failure after partial recovery progress, populated invocation histories, or full P3 recovery,
crash/refusal, cancellation and process-containment acceptance. No live provider, account,
credential, model or paid action was used.

## 294. M2-R1 bounded Attempt history authority direction reviewed (2026-11-11)

An independent contract review approved the design direction in
[M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md). The Product Run
genesis must contain no Steps or Attempts; legacy noncanonical Product Runs cannot gain automatic
failover authority from a current-head inspection. After a fully validated v1-to-v2 migration with
a durable baseline, normal v2 reads can follow the current head to one cumulative receipt, and
exact-revision lookups can validate the named receipt without replaying every Run revision. Full
history validation remains required for migration and explicit integrity inspection.

An automatic failure class requires an exact current Run/round trigger and one matching invocation
with a settled `RECEIVED` result whose outcome and start/finish timestamps match the Attempt.
Missing, open, mismatched, or unsettled evidence is `UNRESOLVED`, not provider or quota evidence.
Explicitly reconciled Attempts retain their separate `RECONCILED` authority and existing
continuation route; reconciliation does not prove quota or permit automatic cross-profile failover.

This is a reviewed design direction only. The all-writer maintenance fence, crash-recoverable v2
baseline, migration, bounded store APIs, AccountBinding persistence, provider identity enforcement,
and RUNNING retry implementation are not complete. No runtime behavior changed. Documentation
diff, local link target, whitespace, and ASCII checks passed; no application test was required or
run. No live provider, account, credential, model or paid action was used. R1 and M2 remain open.

## 295. M2 maintenance manager feasibility assessment (2026-11-11)

A read-only assessment of the local systemd 259.9 manager found unit/job lifecycle methods but no
native nonce-bound maintenance lease or authenticated status method. Both user and system managers
reported `degraded`; this did not establish service readiness or containment. AppArmor was enabled
in the kernel, but the inspected process was `unconfined` and the loaded profile set could not be
verified. The available evidence therefore does not establish a same-UID SQLite fence. See the
[maintenance authority protocol](M2_MAINTENANCE_AUTHORITY_PROTOCOL.md#local-system-manager-assessment-2026-11-11)
and its references to the official systemd Manager D-Bus API and execution documentation.

No host or service configuration changed. This does not rule out a separately implemented helper,
but the existing-manager option remains unverified. A privileged broker remains a separate
product/platform decision. No maintenance authority, MAC/cgroup fence, baseline, or migration was
implemented or exercised; v2 migration stays disabled. No provider, account, credential, model, or
paid action was used.

## 296. M2-P3 installed child second Task-page failure fences recovery (2026-11-11)

The installed-wheel fixed-fake recovery regression now parameterizes failure on the first and second
`SQLiteTaskStore.list_project_tasks` call. The second case seeds 129 Tasks so page one returns 128
items and a continuation cursor; the child completes that read and then fails on page two. Both
cases verify recovery remains fenced: the owner is `RECOVERY_REQUIRED`, process ABSENT, owner lock
AVAILABLE, and START PENDING. The original Task and Run remain unchanged, the Run has no Attempts,
and the Task, Execution and Invocation database bytes match their pre-recovery snapshots.

The focused command
`uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_task_page_failure_fences_recovery_without_data_changes`
passed with 2 cases. Ruff lint, formatting, and `git diff --check` passed. This is offline fake
installed-wheel evidence only; populated invocation history, failure after partial recovery proof,
live provider behavior and full P3 host process containment remain open. No provider, account,
credential, model or paid action was used.

## 297. M2-P3 Task-page failure preserves populated history (2026-11-11)

The installed-wheel Task-page failure regression adds a second-page variant with a populated
current Run on the first page. The test uses ExecutionStore and InvocationStore contracts to append
a Step and running Attempt, register and settle a fake provider response, and then settle the
Attempt as `SUCCEEDED`. It verifies the Task is in the successfully read first page before the child
fails on page two. No provider adapter or live account is invoked.

The recovery child remains fenced with `RECOVERY_REQUIRED`, process ABSENT, owner lock AVAILABLE,
and START PENDING. The settled Attempt, received Invocation, Task and Run remain equal to their
pre-recovery values; Task, Execution and Invocation database bytes are unchanged. This establishes
preservation of populated history during the failed scan. It does not establish InvocationStore
read traversal: `ProductRunner._recover_only_locked` returns READY for a Task with no open Attempts
before looking up a settled Attempt's Invocation. Failure after partial recovery proof remains
outside this test.

The focused first-page, empty-history second-page, and populated-history second-page cases passed:
`uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_task_page_failure_fences_recovery_without_data_changes`
(3 passed). Ruff lint, formatting and `git diff --check` passed. This is offline fake
installed-wheel evidence only; full P3 crash, refusal, cancellation and host containment acceptance
remain open. No provider, account, credential, model or paid action was used.

## 298. M2-P3 installed owner retries lost proof acknowledgement (2026-11-11)

The installed-wheel `CODEX_PROCESS_BOUND_V1` fake-owner regression exercises recovery after a
durable process-use proof append loses its acknowledgement. Generation 2 creates two `OBSERVED`
process-use records through the local fake AppServer. The test-only recovery-child wrapper delegates
the first `PROVEN_EMPTY` append to `SQLiteProviderInvocationStore.append_process_use_event`; after
the method returns from its SQLite transaction, the wrapper writes a marker outside the Runtime
root and raises before the caller receives the acknowledgement.

The same START remains PENDING with the generation-2 owner `RECOVERY_REQUIRED`, process ABSENT and
owner lock AVAILABLE. Readback confirms one record contains exactly `OBSERVED, PROVEN_EMPTY` while
the other remains `OBSERVED`. Retrying the exact same START does not reinject the failure, resolves
the already committed proof, writes the other proof once, and starts generation 3. Both generation-2
records then contain exactly one `PROVEN_EMPTY`; STOP exits generation 3 with code 0 and releases the
owner lock.

The source-external command
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement`
passed with 1 test in 41.04 seconds under Python 3.13.12. `uv run --locked ruff check
tests/unit/test_product_process_controller_recovery.py`, Ruff formatting check, and
`git diff --check` passed. The provider/AppServer and process-bound composition are offline fakes;
no live provider, account, or privileged system manager was used. The injected failure is an
exception after commit, not abrupt process death inside SQLite append. Real systemd/cgroup behavior
and full P3 crash, refusal, cancellation and host-containment acceptance remain open.

## 299. M2-P3 installed owner retries failed exact-unit stop (2026-11-11)

Source test commit: `e2425a6` (`test: cover failed exact-unit recovery stop`), adding
`test_installed_wheel_recovery_retries_failed_exact_task_unit_stop` in
`tests/unit/test_product_process_controller_recovery.py`. The offline installed-wheel fake-owner
test begins with a SIGSTOPed exact TaskAttempt PID/start-time identity. On the first recovery START,
a test-only wrapper injects one exception before the exact-unit stopper delegates. The same process
remains live; generation 2 remains `RECOVERY_REQUIRED`, the same START remains PENDING, the owner
lock is AVAILABLE, Task/Run/invocation records are unchanged, and process-use records remain
`OBSERVED`-only.

Retrying the same START reuses the marker-bound process-use/unit identity, resumes and normally stops
that exact process, and records exactly one `PROVEN_EMPTY` event per process use. Recovery reaches
generation 3, which then STOPs cleanly and releases the owner lock. This shows retry after the
pre-delegation stopper exception without substituting another process identity.

The focused Python 3.13.12 selector passed 1 test with 32 deselected in 23.69 seconds; the
independent critic rerun passed 1 test in 23.83 seconds. Ruff lint and formatting checks and
`git diff --check` passed. The evidence is limited to an offline fake AppServer and test-only
installed-wheel owner composition. It does not establish real systemd/cgroup or live-provider
behavior. Full P3 recovery, crash/refusal, cancellation and host process-containment acceptance
remain open.

## 300. M2-P3 installed owner recovers after proof commit child exit (2026-11-11)

Source test commit: `24ff275` (`test: cover recovery child proof ack exit`). The installed-wheel
lost-proof-ack test now runs both the existing commit-then-exception case and an abrupt child-exit
case. In exit mode, the test wrapper first calls the real
`SQLiteProviderInvocationStore.append_process_use_event`, waits for it to return, writes a marker
outside the Runtime root, then calls `os._exit(73)` before returning the event to the recovery
coordinator. The captured recovery child is asserted to have exit code 73.

The same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, owner process ABSENT, and
owner lock AVAILABLE. Readback shows one generation-2 process-use record with exactly
`OBSERVED, PROVEN_EMPTY` and the other with `OBSERVED` only. Retrying the exact START reaches
generation 3 and preserves exactly one `PROVEN_EMPTY` per process-use record; generation 3 then
STOPs with exit code 0 and releases the owner lock.

The source-external Python 3.13.12 command
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement`
passed both parameter cases. The independent critic run also passed both cases in 77.09 seconds.
Ruff lint/format and `git diff --check` passed. The injected termination occurs only after the SQLite
append method has returned; this does not simulate death during an open SQLite transaction. Evidence
is limited to the offline fake AppServer and installed-wheel owner composition, not real
systemd/cgroup or live-provider behavior. Full P3 recovery, crash/refusal, cancellation and host
process-containment acceptance remain open.

## 301. M2-P3 installed owner retries before proof append child exit (2026-11-11)

Source test commit: `26dc031` (`test: cover preappend recovery child exit`). The installed-wheel
lost-proof-ack test now has three modes: commit followed by an exception, commit followed by
recovery-child exit 73, and recovery-child exit 72 before the proof append. In the new mode, the
coordinator has constructed a `PROVEN_EMPTY` event and called the test wrapper, which writes an
external marker and exits before delegating to `SQLiteProviderInvocationStore.append_process_use_event`.

After exit 72, the same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, owner process
ABSENT and owner lock AVAILABLE. Readback confirms both process-use records still contain only
`OBSERVED`; no `PROVEN_EMPTY` was appended. Retrying the exact START bypasses the marker-gated
injection, re-observes the retained generation, writes exactly one `PROVEN_EMPTY` per record, and
reaches generation 3. STOP exits generation 3 with code 0 and releases the lock.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement`
passed 3 cases. The independent critic ran the new case (1 passed in 33.38 seconds) and reused its
prior accepted results for the unchanged exception and post-commit exit cases. Ruff lint/format and
`git diff --check` passed. This proves exit before append starts, not death inside an open SQLite
transaction. The evidence is limited to the offline fake AppServer and installed-wheel owner
composition, not real systemd/cgroup or live-provider behavior. Full P3 recovery, crash/refusal,
cancellation and host process-containment acceptance remain open.

## 302. M2-P3 installed owner recovers after Task stop child exit (2026-11-11)

Source test commits: `faf07b0` (`test: cover post-stop acknowledgement loss`) and `c928f1b`
(`test: stabilize exact-stop recovery ordering`). The installed-wheel exact-stop test adds an
abrupt-exit mode after the fake exact-unit stopper returns and the retained TaskAttempt PID/start
identity is absent, but before recovery receives the `UnitStopResult`. The recovery child writes an
external marker and calls `os._exit(74)` at that boundary. The prior exception mode, which fails
before delegation, remains covered.

After exit 74, the same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, process ABSENT,
owner lock AVAILABLE, and both process-use records `OBSERVED`-only. Task, Run and Invocation facts
remain equal to their pre-recovery values. The exact START retry observes the retained unit as
stopped without calling the stopper again, appends exactly one `PROVEN_EMPTY` event per process use,
reaches generation 3, and STOPs cleanly.

The test controls the two random process-use prefixes so the live TaskAttempt record sorts before the
stopped quota-observation record. This is necessary to exercise the intended stop boundary because
the fake subtree observer reports any live process in the profile; processing quota first correctly
refuses while the TaskAttempt process is still live. The test asserts the retained purpose order.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_failed_exact_task_unit_stop`
passed both modes (2 passed in 49.38 seconds). The independent critic also ran the exit mode (1
passed in 24.67 seconds). Ruff lint, formatting and `git diff --check` passed. This is offline fake
installed-wheel evidence only; it does not establish real systemd/cgroup or live-provider behavior.
Full P3 recovery, crash/refusal, cancellation and host process-containment acceptance remain open.

## 303. M2-P3 installed owner recovers after final proof child exit (2026-11-11)

Source test commit: `db35247` (`test: cover final proof ack child exit`). The installed-wheel
lost-proof-ack test adds a `final_exit` mode that calls the real SQLite append for the first
`PROVEN_EMPTY` event and returns its acknowledgement, then calls the real append for the second
event, writes an external final-commit marker and exits the recovery child with code 75 before
returning the final acknowledgement. This terminates after both proof commits and before recovery
consumes the complete result.

After exit 75, the same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, process ABSENT
and owner lock AVAILABLE. Both generation-2 process-use records contain exactly `OBSERVED,
PROVEN_EMPTY`. Task, Run and Invocation facts remain equal to their pre-recovery values. Retrying the
same START performs no further proof appends, preserves exact process-use records and Task facts,
reaches generation 3 and STOPs cleanly.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement`
passed four modes (4 passed in 154.10 seconds). The `final_exit` case passed a separate focused run
(38.65 seconds) and an independent critic run (37.75 seconds). Ruff lint, formatting and
`git diff --check` passed. This is offline fake installed-wheel evidence only; it does not establish
real systemd/cgroup or live-provider behavior, and does not simulate termination inside an open
SQLite transaction. Full P3 recovery, crash/refusal, cancellation and host process-containment
acceptance remain open.

## 304. M2-P3 installed owner recovers before UNKNOWN Attempt write (2026-11-11)

Source test commit: `112ab1c` (`test: cover crash before unknown attempt write`). The installed-wheel
active-Task recovery test adds an `unknown_write_exit` mode. In the recovery child, a wrapper matches
the exact retained Task and Attempt when the proposed Run bundle closes that Attempt as `UNKNOWN`.
This write is reached after the exact process-boundary proof has been validated and accepted. The
wrapper records the Task, Run, Attempt and outcome in an external marker, then exits with code 76
before delegating to `ProductRunner._write_bundle`.

After exit 76, the same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, owner process
ABSENT and owner lock AVAILABLE. Both generation-2 process-use histories are exactly
`OBSERVED, PROVEN_EMPTY`, but the original Task, Run and Invocation remain unchanged because the
UNKNOWN bundle write did not begin. The fake fixture asserts no planned or live actions. Retrying
the same START retains the original invocation identity, does not duplicate proof events, and
reconciles the original Attempt as `FAILED` under `RUNNER` authority with `effects=UNKNOWN` and
workspace checkpoint evidence. Generation 3 starts and STOPs cleanly. The test inspects the original
Attempt lineage without asserting the total number of later Attempts or turns.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_failed_exact_task_unit_stop`
passed all three modes. The independent critic ran the new mode (1 passed in 26.68 seconds). Ruff
lint, formatting and `git diff --check` passed. Evidence is limited to the offline fake installed-
wheel composition; it does not establish live-provider or real systemd/cgroup behavior. Full P3
recovery, crash/refusal, cancellation and host process-containment acceptance remain open.

## 305. M2-P3 installed owner recovers after UNKNOWN projection child exit (2026-11-11)

Source test commit: `f21b369` (`test: cover crash before unknown attempt projection`). The installed-
wheel active-Task recovery test adds an `unknown_project_exit` mode. In the isolated recovery child,
a test-only `ProductRunner._project` wrapper rereads the exact Run and Attempt and requires that the
original Attempt is already durably `UNKNOWN`. It writes an external marker and exits with code 78
before delegating to the Step/Task projection.

After exit 78, the same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, owner process
ABSENT and owner lock AVAILABLE. Both process-use histories are exactly `OBSERVED, PROVEN_EMPTY`.
The Task and Invocation are unchanged; the original Run Attempt is `UNKNOWN` with no reconciliation.
Retrying the same START completes projection and reconciliation for that original Attempt as
`FAILED` under `RUNNER` authority with `effects=UNKNOWN` and workspace checkpoint evidence. The
original invocation identity is retained and no proof events are added. The fixture confirms that
planned and live action lists are empty. Assertions inspect the original Attempt lineage and do not
bound the total number of later Attempts or turns.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_failed_exact_task_unit_stop`
passed all four modes. The new mode passed a separate focused run and an independent critic run (1
passed in 24.23 seconds). Ruff lint, formatting and `git diff --check` passed. This is offline fake
installed-wheel evidence only; it does not establish real systemd/cgroup or live-provider behavior.
Full P3 recovery, crash/refusal, cancellation and host process-containment acceptance remain open.

## 306. M2-P3 installed owner retries completed recovery before ClaimStart child exit (2026-11-11)

Source test commit: `b3ce792` (`test: cover crash after completed recovery before claim`). The
installed-wheel active-Task recovery test adds `completion_before_claim_exit`. A child-side
`_apply_claim` wrapper verifies that the exact retry START is still PENDING and generation 2 is
durably FAILED with `recovery_only=true`, writes an external marker, and exits with code 79 before
delegating the claim.

After exit 79, generation 2 remains current, the same START remains PENDING, the old owner process
is absent and its lock is available. Both generation-2 process-use records retain
`OBSERVED, PROVEN_EMPTY`, and the original Attempt retains its completed `RUNNER` reconciliation
with `effects=UNKNOWN`. Retrying the same START instruments the actual child checks: exact old-owner
process observation, revalidation of the two already-proven process-use records without new proof
appends, successful Task/Project continuity scan, and validation of the held owner lock. The claim
gate requires successful process-use validation before the scan and lock validation after it before
delegating to real ClaimStart. The same command reaches generation 3 and STOPs cleanly. The original
invocation identity and reconciliation are retained; no duplicate proofs or reconciliation are
created.

The source-external Python 3.13.12 focused selector
`/tmp/m2-p3-proof-ack-venv/bin/python -I -m pytest -q tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_failed_exact_task_unit_stop`
passed all five modes (5 passed in 127.94 seconds). The new mode passed alone, and independent
review ran it again (1 passed in 23.39 seconds). Ruff lint, formatting and `git diff --check`
passed. This evidence is limited to the offline fake installed-wheel composition; it does not
establish live-provider or real systemd/cgroup behavior. Full P3 recovery, crash/refusal,
cancellation and host process-containment acceptance remain open.

## 307. M2-T1 Product API submission replay through fixed-fake owner reconciled offline (2026-11-11)

Source test commit: `b631691` (`test: arm owner cleanup before startup`). The new Product API/owner
integration test buffers the committed submission `202` response without forwarding it, then raises
an `OSError` outside the application. The client observes the transport failure and retries the
exact POST, receiving the same durable `QUEUED` receipt and Task ID. The fixed-fake Product owner
reconciles that retained request; API Task detail/list and TaskStore expose one Task with the same
snapshot and initial `run.1`. The initial Run contains no Attempts, and the retained submission is
`RECONCILED` with no queued duplicate.

The test directly queried the configured fake quota observer and received `UNKNOWN`; no Attempt was
persisted, but this does not prove that the owner visited the quota gate or invoked the observer.
Clean STOP returned success with child exit code 0 and an available owner lock; the test reacquired
the lock. Its finalizer attempts STOP if START raises after spawning. Focused pytest passed (1 test),
scoped Ruff lint and format passed, and `git diff --check` passed. An independent critic reran the
focused test and approved the change.

This is offline fixed-fake submission-to-owner evidence only. It does not close review delivery,
full T1, the owner quota-gate evidence gap, full P3 recovery, real systemd/cgroup containment, or live
provider behavior. No external provider or account action was used.

## 308. M2-T1 Product report-to-review API sequence tested offline (2026-11-11)

Source test commit: `4fcf5bc` (`test: cover Product review report closure flow`). A new TestClient
sequence reads the exact canonical current report, uses its returned artifact ID and digest for the
approval POST, and verifies COMPLETED Task/Run state plus the stored review and closure Run revision.
Exact replay returns the same receipt without changing the review or Run. A changed artifact ID is
rejected with 409 and leaves the retained review and closure facts unchanged.

The test uses `FakeReviewRunner` and in-memory stores. It demonstrates the composed Product API
sequence but not real ProductRunner closure persistence, changed artifact-byte refusal, or moved
workspace-head refusal. Focused pytest passed (1 test), scoped Ruff lint/format and `git diff --check`
passed, and an independent critic reran and approved the test. This is partial API-level offline
evidence only; full T1 and P3 remain open. No live provider, account, credential, model, or paid
action was used.

## 309. M2-T1 real ProductRunner review API closure and moved-head refusal tested offline (2026-11-11)

Source test commit: `631a285` (`test: exercise real Product review API closure`). The new integration
test uses `product_runner_support.make_env` to provision SQLite-backed configuration, Task,
ExecutionStore, invocation, and artifact stores with a real Git-backed WorkspaceManager. A
deterministic AVAILABLE observer and the actual ProductRunner use only `FakeProviderAdapter` to
produce a persisted ProductChangeReport result.

The Product API reads the canonical current report. An empty Git commit moves the Task workspace head;
approval with the report's exact artifact ID and digest is refused with 409 and no Review is stored.
The test restores the published head, submits the same exact approval, and verifies persisted
COMPLETED Task/Run state, Review identity/digest/head, and closure Run revision. Exact replay returns
the same receipt without changing Task or Run. A changed artifact ID is rejected with 409 without
mutation.

Focused pytest passed (1 test), scoped Ruff lint/format and `git diff --check` passed, and an
independent critic reran and approved the test. The API uses a test-only resource wrapper and does
not exercise the full Runtime resource factory or owner process, artifact-byte tampering, or restart
after partial closure. This is offline evidence only; full T1 and P3 remain open. No live provider,
account, credential, model, or paid action was used.

## 310. M2-P3 proof append transaction-interior crash recovered offline (2026-11-11)

Source test commit: `0150c99` (`test: cover proof append transaction crash recovery`). The installed-
wheel recovery matrix adds `txn_exit`. In the child, a test-only wrapper around the real invocation
store transaction waits until `append_process_use_event` has inserted and reread a `PROVEN_EMPTY`
row, verifies sequence 2 and `connection.in_transaction`, writes a marker, and calls `os._exit(76)`
before the original transaction context can commit.

After child death, parent readback verifies both generation-2 process-use histories still contain
only `OBSERVED`; the uncommitted proof is absent, the exact START is PENDING with
`RECOVERY_REQUIRED`, the child is absent, the owner lock is available, and Task/Run/Invocation facts
are unchanged. Retrying the same START takes fresh observations, appends exactly one
`PROVEN_EMPTY` per process use, reaches generation 3, and STOPs cleanly.

The source-external Python 3.13.12 selector
`/tmp/m2-p3-txn-selector.70GXGz/venv/bin/python -m pytest -q 'tests/unit/test_product_process_controller_recovery.py::test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement[txn_exit]'`
passed (1 test); scoped Ruff lint/format and `git diff --check` passed. An independent critic reran
the selector and approved the change. This proves process death before SQLite commit, not power-loss
durability, death during `COMMIT`, or real systemd/cgroup containment. Full P3 and M2 remain open; no
live provider or account action was used.

## 311. M2-P3 recovers live unit with intent-only process-use record (2026-11-11)

Source test commit: `e5a32b3` (`test: cover intent-only process unit recovery`). The installed-wheel
fixed-fake exact-stop recovery test adds `intent_only_exit`. After START has durably retained the
Task process-use intent and spawned its fake unit, a child-side interception exits with code 80
before the `OBSERVED` append. The test reads the fake unit inventory and verifies the retained intent
and running unit share the exact process-use ID, unit name, PID, start ticks and capsule digest. The
process-use event history is empty and the inventory contains no unrecognized unit; Task, Run and
Invocation state at the crash point remains unchanged.

Retrying the exact recovery START stops the matching unit and stores `INTENT_TO_PROVEN_EMPTY`. The
recovery child then exits with code 79 after generation 2 is durably `FAILED` with
`recovery_only=true`, but before ClaimStart. The same START remains `PENDING`, the owner is absent and
the lock is available. The interrupted Attempt is `FAILED` without reconciliation at this point;
its Invocation key and plan remain intact. Retrying this same START reaches generation 3 without a
second stop or proof append and without further Task/Run/Invocation mutation, then STOPs cleanly.

The source-external Python 3.13.12 focused `intent_only_exit` selector and the existing
`completion_before_claim_exit` selector each passed; independent review reran both (2 passed in
50.29 seconds). Scoped Ruff lint/format and `git diff --check` passed. This is offline fake
installed-wheel evidence; it does not establish live-provider or real systemd/cgroup behavior. Full
P3 and M2 remain open; no live provider, account, credential, model, or paid action was used.

## 312. M2-P3 installed recovery after turn/start acknowledgement loss (2026-11-11)

Source test commit: `35de830` (`test: cover turn-start acknowledgement loss recovery`). The
installed-wheel fake AppServer fixture durably records the first `turn/start` request, withholds its
reply, and stays live until recovery stops its exact process-use unit. The test orders the retained
Task process-use ID before the quota-observation ID and verifies that ordering, since the fake
subtree observer sees every live unit in the profile tree. Before recovery, the marker PID and start
ticks match the retained Task-unit inventory; killing the owner leaves that fake unit live and the
owner lock available.

Recovery stops the old Task unit and proves it empty, then records `PROVEN_EMPTY` for the retained
Task and quota process-use records. The original Attempt is reconciled as `FAILED` with `RUNNER` and
`UNKNOWN` effects only after the proof timestamp. Its original Invocation key and plan remain
unchanged in `DISPATCHED` with no receipt. The Task remains `RUNNING`, without Review or closure;
generation 2 starts and stops cleanly. Cleanup uses the exact fake process PID and start-time
identity with bounded pidfd signaling.

The source-external Python 3.13.12 installed-wheel selector passed (1 passed, 42 deselected); an
independent reviewer rebuilt the wheel and reran the selector (1 passed). The fake AppServer unit
module passed 13 tests. Scoped Ruff lint/format and `git diff --check` passed. This proves offline
fake AppServer request receipt before acknowledgement loss and recovery of the original invocation;
it does not establish real-provider execution or systemd/cgroup containment. Full P3 and M2 remain
open; no live provider, account, credential, model, or paid action was used.

## 313. M2-P3 thread-start experiment left unaccepted (2026-11-11)

A local test-only experiment on a fresh topic worktree based on `develop` at `698c1f3` attempted to
cover owner death after the fake AppServer received `thread/start` and before it replied. The fake
AppServer durably retained that request and its PID matched the Task process-use inventory. Before
the test killed the owner, it found the retained Invocation was `PLANNED`, not the test's expected
`DISPATCHED` phase. The focused source-external installed-wheel run therefore had one passing
`turn/start` case and one failing `thread/start` case (1 failed, 1 passed, 42 deselected). The local
fake AppServer unit file passed 14 tests. No owner death or recovery occurred in the failing case.

Source inspection explains the phase boundary: `CodexAppServerAdapter._start_thread` sends
`thread/start` before `_start_turn`; the turn dispatch handoff is the point that marks the Invocation
`DISPATCHED`. `ProductRunner._resolve_inflight` routes `PLANNED` Invocations through
`_retire_undispatched`, which records `NOT_STARTED` for the Attempt. This source path was not
exercised by the failed installed-owner scenario. The experiment does not show a product defect or
accepted recovery evidence. Its uncommitted source changes were discarded at the user's direction;
the accepted turn-start acknowledgement-loss evidence remains in section 312.

The initial test stopped before killing the owner and is not recovery evidence. A separate completed
installed-wheel test covers that recovery boundary in section 314. Its `NOT_STARTED` result is scoped
to the Task-turn handoff: it does not establish whether a real provider created a session or incurred
any provider-side resource or billing effect. No live provider, account, credential, model, paid
action, or host configuration was used. Full P3 and M2 remain open.

## 314. M2-P3 installed thread/start acknowledgement-loss recovery (2026-11-12)

The installed-wheel fake AppServer recovery test extends the existing turn-start acknowledgement
case to the earlier Codex setup boundary. In generation 1, the fake AppServer durably records
`thread/start` and withholds its response. The retained Task Attempt is `PENDING`; its exact
Invocation remains `PLANNED` with no receipt, and the first-generation fake process has not received
`turn/start`. The test kills the owner after confirming the exact fake process identity and owner
lock state.

Retrying the same START creates generation 2. Recovery stops the original Task process-use unit and
proves both exact Task and quota process-use records empty. The original Attempt is then `FAILED`
with no start time or `AttemptReconciliation`; its same Invocation key and plan are `RECEIVED` with
the runner-authored `FAILED` / `NOT_STARTED` receipt, `effects=NONE`, no start time and
`provider_session_ref=None`. The Task remains `RUNNING`, with no Review or closure. Generation 2
stops successfully with exit code 0 and the owner lock available.

This proves the fake AppServer received a setup RPC before the Task-turn dispatch marker and that
recovery retires the original Task turn only after process-use proof. `NOT_STARTED` means no
`turn/start` Task request crossed the dispatch handoff; `effects=NONE` covers the absence of Task
turn action effects. The missing `thread/start` acknowledgement does not prove whether a real
provider created a session, whether that session can be found or cleaned up, or what billing/resource
effects it has. This is offline fake evidence, not live Codex or real systemd/cgroup containment.

The source-external Python 3.13.12 installed-wheel pair passed (2 passed, 42 deselected), covering
both `turn/start` and `thread/start` acknowledgement loss. Scoped Ruff lint/format and
`git diff --check` passed. Independent review approved the test and boundary clarification; it also
confirmed that recovery reaches retained Attempt resolution after process-use proof without
dispatching another Task turn.
Full P3 recovery, refusal, cancellation and host containment acceptance remain open; M2 remains
open.

## 315. M2-T1 installed fixed-fake API Task and review closure (2026-11-12)

Source commit: `afe3563` (`fix: retry transient busy Product scheduler visits`) on
`test/m2-t1-api-owner-e2e`. The source-external installed-wheel sequence starts with the default
Product quota observer still returning UNKNOWN for availability and billing. A test-only child
bootstrap supplies explicit `TEST_FIXTURE` AVAILABLE/SUBSCRIPTION_INCLUDED evidence for the fixed
fake owner; it does not change production admission or ordinary startup.

The protected Product Task API retains one exact submission. An exact retry returns the same
receipt and Task ID. The installed `FIXED_FAKE_V1` owner reconciles it into one Task and `run.1`,
executes one `agent.fake` Attempt through `FakeProviderAdapter`, and publishes the result artifact
and review report. The API returns the exact report target and workspace head. Approval persists
COMPLETED Task/Run state and journal-verified review/closure facts. Exact review replay leaves
stored Task and Run unchanged; a changed artifact ID returns 409 without mutation. Before explicit
STOP, the test observes the owner still running with no terminal marker. STOP succeeds with exit
code 0 and the owner lock available.

The sequence exposed a narrow concurrency failure: API review can hold the per-Task runner lock
while the owner scheduler enters `ProductRunner.recover`, whose nonblocking lock reports
`RunnerBusy`. The owner previously treated this transient contention as generation-wide
uncertainty. `ProductRuntimeOwnerLoop` now catches only `RunnerBusy` from `scheduler.run_one` and
returns an IDLE turn for a later durable-state reread. Other scheduler, queue, and fencing failures
retain the existing fail-closed path. A deterministic owner-loop regression makes the first visit
raise `RunnerBusy`, then proves the next visit and clean STOP.

The source-external Python 3.13.12 wheel owner regression passed (1 passed, 192 deselected), and
the full API-owner module passed (2 passed). Scoped Ruff lint/format and `git diff --check` passed.
The three changed-file mypy run has only the same three pre-existing diagnostics; full repository
mypy has 48 diagnostics, matching the unmodified baseline. Five broader owner-loop timeout tests
also reproduce on baseline `d464511`, so this change does not claim to resolve them. Independent
review approved the behavior, test isolation, exact closure and STOP evidence. This is offline fake
provider evidence only; full T1, P3 recovery/refusal/cancellation and host containment, live Codex,
and M2 remain open. No live provider, account, credential, model, paid action, or host configuration
was used.

## 316. M2-U1 mobile route focus retained through async renders (2026-11-12)

Source commit: `a06641c` (`fix: retain page focus after mobile navigation`). Product UI route
activation now moves keyboard focus to the new page H1 when navigation starts from the application
or mobile sidebar. The H1 has a stable focus key, and region rerenders restore a matching keyed
element even when it is not a form control. This preserves the H1 through asynchronous Product page
reads while retaining existing keyed-control restoration. Brand and internal route links use the
same navigation path; Back/Forward focus the corresponding heading when focus was within the app.

Independent review approved the latest source and reran a local Chrome check at 390x844 against a
disposable Product API state. Enter opens the menu and focuses Close; Escape returns focus to Menu.
Navigating to Tasks focuses `Current Tasks`; after the empty Tasks GET completes, the H1 remains
focused and the loading message is gone. Refresh Tasks restores its keyed button. The recorded
Runtime read also retains its H1, and Back/Forward preserve the route heading. Focus outlines were
3px and visible; no horizontal overflow was observed. Keyboard theme switching persisted across a
reload. The browser MCP capture tool was unavailable, so this check used local Chrome over CDP.

The Product requests were read-only GETs against disposable state; no Task was submitted and
Runtime was not started. The pass does not cover populated Product workflows, screen-reader output,
all viewport sizes, account operations, live execution, or complete U1 acceptance. Selected text
contrast pairs were separately checked against the current tokens: light body 12.58:1, muted
5.08:1, active navigation 5.02:1, error 4.80:1 and disabled 5.88:1; dark body 12.17:1, muted
7.22:1, active navigation 4.79:1, error 5.99:1 and disabled 6.86:1. This is partial keyboard and
narrow-layout evidence. M2-U1, full T1, P3, R1, live admission, and M2 remain open. No live
provider, account, credential, model, paid action, or host configuration was used.

## 317. M2-P3e retry waits for inherited Runtime owner-lock descriptor (2026-11-12)

Source commit: `f0043f3` (`test: cover inherited Product owner lock on retry`). The existing P3e
installed-wheel gate held a separate parent-owned `LocalOwnerLock`; this follow-on covers an
inherited duplicate of the exact open `runtime-owner.lock` flock description. It uses a disposable
fixed-fake owner and external installed wheel, with no production source changes.

The test starts generation 1 and confirms the retained process identity. It SIGSTOPs the exact child
and waits until bounded process observation reports state `T` before registering STOP, removing the
idle-owner race. It then kills the child with STOP PENDING and confirms that exact owner process is
ABSENT and the owner lock AVAILABLE. A helper process receives an `os.dup` of the held lock
descriptor through explicit `pass_fds`; after the parent closes its lease, the helper keeps the
same flock open description alive. Retrying the exact START while the helper holds it returns
TIMED_OUT with the START and old STOP still PENDING, process ABSENT, lock CONTENDED, and no child
candidate. After the helper is released and joined, the same START recovers generation 2, the old
STOP resolves UNKNOWN, and a new STOP reaches STOPPED with lock AVAILABLE.

The source-external Python 3.13.12 installed-wheel selector passed 1 test with 44 deselected.
Scoped Ruff lint/format and `git diff --check` passed. Independent review reran the selector and a
one-second scheduling-delay probe after STOP registration; both passed. This simulates an inherited
descriptor and proves the owner-lock gate and exact retry only. It does not prove Product creates a
fork, process-tree containment, actual systemd/cgroup behavior or the complete P3 crash/refusal/
cancellation matrix. No live provider, account, credential, model, paid action or host configuration
was used. Full P3, R1, live admission and M2 remain open.

## 318. M2-P3j1 process-bound retry after pre-spawn parent crash (2026-11-12)

Source commit: `c2cd02a` (`test: cover process-bound pre-spawn recovery`). A source-external
Python 3.13.12 installed-wheel regression selects `CODEX_PROCESS_BOUND_V1` over a disposable fake
AppServer and profile. It hard-exits the controller after exact START registration and immutable
launch/provider basis binding, but before `Popen`. The command remains PENDING at generation 0 with
no owner or process; the owner lock is AVAILABLE; process-use state and Task, Run and Invocation
database hashes are unchanged. The same command is retried within its original deadline. Bounded
polling confirms exactly one `_launch` call and that its candidate PID remains live through
resolution. Generation 1 reaches RUNNING. `RecoveryCapsuleV2` is captured during the successful
child startup and validated after retry, then the owner reaches STOPPED with the lock AVAILABLE.

Verification: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py
-k process_bound_before_spawn` passed 1 test with 45 deselected in the independent review run.
Scoped Ruff lint/format and `git diff --check` passed. Independent review approved the final test
and reran the selector. This is process-bound pre-spawn fake evidence only; it does not prove
systemd/cgroup launch behavior, process-tree containment, cancellation or the complete P3 matrix.
The V2 capsule does not pre-exist the crash; the successful child captures it and the parent then
validates the retained capsule. No live Codex, model, account, credential, paid action or host
configuration was used. Full P3, R1, live admission and M2 remain open.

## 319. M2 static-check baseline repaired (2026-11-12)

Source commits: `9e81fcd` (`test: fix mypy diagnostics in Product owner tests`) and `346bc75`
(`test: repair stale Product owner and UI shell tests`). Full `uv run --locked mypy src tests` had
48 errors in six test files; it now reports no issues. No `src/` file changed. Eleven narrow
`type: ignore` comments with exact codes remain for `subprocess.Popen` and non-exported module
attribute patches in installed-wheel tests. Two stale tests failed on unchanged develop: three
active-recovery cases constructed `_ProductRuntimeOwnerComposition` without the required
`offline_composition` field added in `3d66e46`, and one UI source assertion pinned pre-`a06641c`
text. The tests now pass `ProductOfflineComposition()` as the production fixed-fake path does, and
the UI assertion checks `closeMenu(false)` inside `navigate()`. Checks: mypy clean on 313 files,
Ruff lint/format, `git diff --check`, `test_product_generation_active_recovery.py` (5 passed),
`test_ui_shell.py` (68 passed). Lead diff inspection accepted the slice.

A full-suite run on `2851971` was not a valid baseline: it ran while several agents ran suites on
the same host, showed timeout-shaped failures near 70 percent, then stalled and was stopped. Under
`uv run`, installed-wheel tests skip with "requires the source-external installed-wheel
interpreter"; they run only through the external venv command in section 323. Known develop
failures reported by implementers: eight tests in `test_product_runtime_resource_factory.py`, and
`test_generation_operation_source_reads_codex_running_head_and_rejects_unverified_stop`, which fails
or hangs. A clean full-suite run on an idle host remains required before M2-A1.

## 320. M2-P3 host finding: user-manager namespaces are not readable unprivileged (2026-11-12)

Section 240 attributed the `PermissionError` on `/proc/<manager-pid>/ns/cgroup` to the agent
execution environment. That attribution is wrong. On the supported host, the `systemd --user`
process of `user@1000.service` holds `CapPrm=CapEff=cap_wake_alarm`, while Harness processes have
`CapPrm=0`; the kernel ptrace access check for `/proc/<pid>/ns/*` therefore returns `EACCES` for
every unprivileged same-UID caller. This is structural for current user managers. Consequently the
production `CODEX_PROCESS_BOUND_V1` launch (`prelaunch_manager_root`), exact stop, observation and
recovery (`pinned_manager_anchor`) all fail closed on this host before any provider effect, and
`tests/unit/scope_support.py` skips the installed systemd owner test. Real scope-layer tests
(`test_codex_scope_launch.py`, `test_codex_product_runner.py`, `test_codex_manager_context.py`)
passed 82 tests on the host on 2026-11-12.

An Opus advisory analysis and an independent Opus security review (PASS, four non-blocking text
fixes) accepted an unprivileged replacement: the Harness must be in the initial cgroup namespace
(nsfs inode `0xEFFFFFFB`); exact equality of the system-manager, user-manager and init.scope
ControlGroup paths with the Harness's strict read of `/proc/<MainPID>/cgroup` proves equal
namespace roots; pidfd-bracketed mount-ID-set equality of manager and Harness `mountinfo`, read
twice, replaces manager mount-namespace object identity with a stated residual window; durable
PROVEN_EMPTY evidence moves to a new V2 variant while V1 stays read-only. See the amendment section
"Unprivileged manager-root attestation amendment" in
[PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md)
(commits `dde6ebd` and `b152e4c`). Implementation status is recorded in section 324.
No host configuration, provider, model, account or paid action was used.

## 321. M2-W2 slice 1: pure Reviewer workflow round model (2026-11-12)

Source commits: `ebaf67c` (`feat: add pure Reviewer workflow round model`) and `8f2f309`
(`fix: tighten Reviewer workflow round identities`). New unwired modules
`contracts/reviewer_workflow.py` and `core/reviewer_workflow.py` implement typed workflow facts, the
fixed policy of three completed Reviewer/Tester rounds and two Developer rework returns, an
event-sourced transition function with exact replay, `FactConflictError` for a changed fact in the
same slot, `ContradictoryEvidenceError` for evidence that belongs to RECOVERING, and
`authorize_closure`, which requires the stored user review. An equal head commit after REJECT
enters the user-review boundary as UNCHANGED_RESULT; Reviewer-authored results, cross-side
Step/Attempt reuse, changed round-1 pins and cross-kind artifact reuse are refused. The proposal now
records slices 2-7 (canonical bytes, journal-derived state, handoff writer, user-review boundary,
LangGraph workflow, live gating). Checks: 69 focused tests including a seeded random walk and an
exhaustive search over a fixed fact alphabet; Ruff; mypy clean. Independent Sonnet review returned
REWORK with one blocking finding (same commit with a different report digest wedged the model),
then PASS on recheck. No storage, graph, provider or Role activation is claimed; W2 remains open.

## 322. M2-R1 ExecutionStore v2-lite protocol accepted (2026-11-12)

Source commits: `2ebf758`, `9494b91` and `242e1d4`. The new
[v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) lets R1 proceed without the OS-level
maintenance fence: an explicit single-transaction ExecutionStore format bump (format_version and
`user_version` 2) adds same-file companion tables `attempt_bindings`, `run_failover` and
`write_companions`; old binaries already refuse v2 at Product preflight, construct, every connection
and post-lock write checks; an explicit upgrade command requires a verified STOPPED head, the owner
lock, absent process observation, rollback journal mode, a hot-journal recovery open and full-history
validation. Attempt creation consumes an IN_PROGRESS round by CAS on the same head; every
open-to-terminal Attempt write carries a round transition; round-only updates cannot install a
non-RESOLVED round while an Attempt is open; a pure settled-invocation classifier returns
UNRESOLVED for missing, unsettled or mismatched evidence. Non-cooperating same-UID writers, bounded
head reads, an authenticated baseline and cross-store atomicity stay unclaimed. Pointer notes scope
the earlier quota-observation, account-binding, history-authority, v2-migration and maintenance
directions without deleting reviewed text. Independent Opus review returned REWORK (one high and
two medium findings), then REWORK on two narrow round-only update and sequencing gaps, then the
lead verified the final fixes. The protocol grants implementation authority for slices a-e in order;
the upgrade command is test-only until slice c. No implementation exists yet; R1 remains open.

## 323. M2-P3 unknown unit, unknown effect and process-bound before-intent coverage (2026-11-12)

Source commit: `6772dde`. Three installed-wheel fake-owner regressions extend the P3 matrix:
(1) a live Harness-prefixed inventory unit that no retained process-use intent names leaves the
retry START PENDING with the owner RECOVERY_REQUIRED, is never observed or stopped (logged exact-unit
calls name only the journaled Task unit), keeps its process live, and leaves process-use, Task, Run
and Invocation facts unchanged; after its removal the same START recovers; (2) an authorized action
whose outcome is UNKNOWN at owner death leaves the Task RECOVERING with one UNKNOWN Attempt and one
UNKNOWN action, the append-only fake AppServer log shows exactly one `turn/start`, and STOP succeeds;
(3) the process-bound pre-spawn test is parametrized with a crash before START registration. The
protocol now documents the serial installed-wheel matrix command (external Python 3.13.12 venv with
the built wheel; `-rs` required; a skip is not evidence). The new tests passed in the external venv
(6 passed with the ack-loss tests). Two matrix runs were taken on a loaded host: the second gave 30
passed, 1 failed, 1 skipped; the failure (`inherited_owner_lock_blocks_same_start_retry`, untouched
by this change) passed alone, and the skip is the host-gated systemd owner test (section 320).
Accepted by lead diff inspection; a clean matrix run on an idle host remains required. Full P3
remains open.

## 324. M2-P3 manager-root attestation implementation status (2026-11-12)

The accepted amendment from section 320 is implemented on branch
`feat/m2-p3-manager-root-attestation` (commits `b4e3230` and `cb7b72b` on top of the amendment
commits) and is merged into `develop` (rebased, commits `e54ab1c` and `24df055`). The change replaces the
manager namespace descriptors with the eight-step attestation, adds `ManagerAttestationError` with
closed reasons, writes only `CodexProvenEmptyProcessUseV2` (V1 frozen read-only, golden V1 bytes
pinned, mixing refused), routes all eight retained-identity comparisons through one helper, and
never opens `/proc/<pid>/ns/*` of another process. Real-host runs exposed four more defects that
the branch fixes and documents: nsfs mountinfo roots, manager scheduler state in the compared
identity, extra systemd 259 `busctl` fields, and Slice/ControlGroup on the Scope interface. The
existing installed systemd owner test asserted PROVEN_EMPTY after a clean STOP, which no code path
writes; the branch changes that expectation to OBSERVED, and the reviewer must confirm it against
the protocol. A new host test kills the owner and recovers the prior generation through the real
attestation with V2 evidence.

Implementer evidence: Ruff lint/format and mypy clean; focused suites pass (manager_context 98,
retained identity 10, scope launch 33, unit stopper 10, unit observer 46, process_use 149, launch
31, recovery 25, cgroup_v2 43 and others). In a source-external wheel venv on the real host,
`-k systemd` across the two installed modules passed 4 and `-k systemd_fake_owner` passed 1. Under
`uv run` the installed test skips by design. The implementer also reports 19 failing tests in
`test_product_runtime_recovery.py` and six failures plus one hang in
`test_product_runtime_resource_factory.py` that fail identically on `346bc75`; these pre-existing
failures are not yet diagnosed. Not run: full suite and the source-external wheel smoke. This is
the first passing real systemd/cgroup owner evidence, but it does not close P3.

Review and merge (2026-11-24): an independent Opus review found no production-code defect
(ACCEPT WITH FIXES, docs and skip-reason fixes applied). The change is merged into `develop` by
fast-forward after a rebase that dropped the duplicate amendment commits. Unreproduced: the
reviewer did not repeat the real-host installed-wheel systemd runs, and a clean idle-host matrix
run is not required under the relaxed working rules. The 19 plus 7 unrelated failures above are
owned by `fix/m2-product-runtime-tests`.

## 325. M2-S1c Codex credential eligibility gate merged (2026-11-12)

Branch `feat/m2-s1-credential-eligibility` is merged into develop and implements the lifecycle
states ABSENT, PRESENT_UNVERIFIED, ELIGIBLE and QUARANTINED from the
[credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md) as a per-profile SQLite record
(`<profiles_root>/<profile_id>/credential-eligibility.sqlite3`, mode 0600, revision CAS,
append-only history, metadata identity only). No public transition reaches ELIGIBLE; only
`verify_authentication` under the held profile lock with an injected verifier can promote it, and
from ELIGIBLE it first durably invalidates. The gate runs under the profile lock before the Codex
Task adapter launch and before every quota observation path, and refuses ABSENT, PRESENT_UNVERIFIED,
QUARANTINED, missing or corrupt records, profile mismatch and changed, missing or unsafe auth files
(quarantining an ELIGIBLE record first) before any spawn; Task refusals are recorded as not
started. A synthetic secret marker never appears in refusals, records or store bytes. Implementer
evidence: 85 new tests plus Codex adapter 206, quota 136, profile home 75 and related suites;
Ruff and mypy without new errors. No real login, provider call or credential bytes were used.

Review: independent Opus review, ACCEPT WITH FIXES. The one major state-machine fix is applied
(`verify_authentication` from ELIGIBLE with a changed auth file quarantines and refuses before the
verifier, instead of rebinding). Wiring tests for the quota-owner gate, adapter launch-identity
confirm and quota credential confirm were intentionally not added under the relaxed rules.

Limits (the disabled-after-refresh limit is superseded by section 334, the owner spawn-gate limit by section 329):
Unscoped `observe_codex_quota` runs the gate without the profile
lock; the lock path is not checked against `<profiles_root>/<profile_id>/profile.lock`; a failed
final pre-spawn identity recheck refuses but quarantines only at the next gate call;
invalidation-persistence failure leaves an ELIGIBLE record usable while reads work (deviation from
the protocol, owner decision pending); a same-uid process in the child's parent directory could
forge the store, so it is not tamper-evident. S1 remains open.

## 326. M2 live Codex composition for CODEX_PROCESS_BOUND_V1 (2026-11-24)

Branch `feat/m2-live-composition`. `ProductLiveCodexComposition`
(`runtime/product_live_composition.py`) is the owner-selected live composition: real systemd and
process-use ports (as in the systemd test composition), `CODEX_PROCESS_BOUND_V1` basis, and
`validate_binary` accepts only
`/home/sr/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex` (exact
path, no symlinks, regular file, owned by the running user, not group/world-writable, user-executable;
settings `cli_version` must equal the 0.166.0 pin; the capsule content digest is checked by the
existing physical-identity verification). It never executes the binary. Fake binaries and any other
path are refused. Fake-specific argv checks (fake wrapper bytes, fixture `HOME`/cwd layout) live in
`ProductOfflineComposition.validate_process_use` and are untouched; the live composition applies the
real equivalents (argv[0] equals the capsule Codex path and the pin, `HOME == cwd` inside the
capsule profile root).

Selection is explicit only: the controller must be given a `ProductLiveCodexComposition` (registers
via `register_live_start`, launches `runtime/product_live_owner_process`, no flag or environment
fallback). `product_owner_process.main` and ordinary Product START stay `FIXED_FAKE_V1`. Startup,
recovery, generation, owner operation and process-use launch accept the new type for basis V1.
Tradeoff: V1 now has two accepted composition types (fake and live); each refuses the other's binary.
No live run, no spawn, no credential use; the binary is not exercised. Offline tests: refusal of
fake and unpinned paths, default selection unchanged. Pre-existing 19 failures in
`test_product_runtime_recovery.py` (missing `submissions` attribute) were seen on develop and are
unrelated.

## 327. Product runtime recovery and resource factory tests repaired (2026-11-24)

The 19 failures in `test_product_runtime_recovery.py` and the 6 failures in
`test_product_runtime_resource_factory.py` were stale test doubles after Product owner changes
(offline composition arguments, submission store on resources, `owner_task_visit` and
`_unit_observer` kwargs, startup error text, `observe_exact_unit` patch target); they were not
host-dependent. The hang (`[complete]` case) was a failing stale stub driving the process-use pump
into its fail-closed retention. A second, real defect surfaced as an order-dependent hang in
`test_provider_config_change_fences_and_owner_loop_awaits_cancelled_work`: `ProductRuntimeOwnerLoop._uncertain`
busy-spun when the finished active task's discard callback had not yet run, because `asyncio.gather`
over only-finished tasks does not yield; it now drops finished tasks before waiting. No test was
weakened, skipped or removed.

## 328. Work-cycle handoff (2026-11-24)

- Inspected local branches and worktrees against develop `d8dc8295226c32a69c65873c107c1448cdac6a42`. The Reviewer/Tester draft branch `2a750a8390d9eda5b29c3bc2024851509aef65a6` is superseded by develop commits `f4bbf57840cca420614950e4a2db92cea40ec7ea` and `e20cab9` and must not overwrite the approved definition.
- Open unmerged branches: incomplete spending guard `de9bceaaf774c5da4f99ef9020ebe01560fa6428`; historical fixture publication design `7d1f3239d140fc4438b2044b6d2eb86330ad7149`; resume switch `29c01ce32fa129dd74feca50c781b0d348481d2a`, which touches the excluded Codex adapter; and parent-exit evidence `8d1f350cf66f7b6c10f2a83cc0884628f3ab9030`, whose final fix remains unreviewed. None was integrated in this cycle. Product live admission, S1 recovery, R1 and M2 remain open.
- Checks: inspected branch histories, worktree list, status, the Reviewer/Tester draft and current Role history. Documentation-only handoff: `git diff --check` and ASCII check passed. No application tests or live provider actions were run. Untracked `.worktrees/` and `docs/RUNTIME_DIAGNOSTIC.md` were preserved. No blocking issue for this handoff; the excluded adapter blocks changes to the resume branch in this cycle.

## 329. M2-S1c codex-profile commands, owner spawn gate and account check (2026-11-24)

Branch `feat/m2-s1c-profile-commands`. `operator codex-profile observe|verify <profile>` run
`observe_auth_file` and `verify_authentication` under the profile lock; the real verifier
(`credential_verifier.py`) starts the pinned App Server for `initialize` (version pin),
`config/read`, `account/read` and `account/rateLimits/read` only and maps to `SUCCESS`,
`UNAUTHORIZED` or `BILLING_UNKNOWN` (others `FAILED`/`AMBIGUOUS`); it is injectable and tests use the
offline fake server. The owner process-use launch handler now applies `require_eligible_credential`
before the launch handler (closes the section 325 limit). `select_agent` skips a candidate whose
observed account hash differs from the catalog hash, and the adapter refuses before `thread/start` on
the same mismatch. (Own-refresh quarantine superseded by section 334.) Tradeoff:
lock-only acquisition and no `--codex-binary` option (the pinned release path is fixed). Not run live;
the owner runs the login and `verify`. Checks: focused ruff, mypy and pytest only; three new tests.


## 330. M2-U2 read-only Codex profile status (2026-11-24)

Branch `feat/m2-u2-profiles`. `GET /api/v1/product/codex/profiles` (Product API, same Host/loopback
protection) lists catalog profiles of `provider.codex` with the local credential eligibility record
(state, last reason code, revision, update time; `RECORD_MISSING` and similar are explicit unreadable
states), the profiles root, and the display-only login, observe and verify commands. UI: new
"Codex profiles" page (Product mode only) with a text state label per profile, a disabled "Allow
credit use" button with a reason, and the commands as focusable read-only text; no control executes
anything. It reads records only: no process, provider call, auth.json or secret bytes. Tradeoff: the
Harness persists no quota observation yet, so quota, freshness and billing class are always shown as
unknown (the response shape already carries observed_at/source/freshness for later); account
mutations, remove/disable and duplicate-bucket handling of M2-U2 stay open. Checks: ruff, mypy, UI
shell and Product API tests, one new API test (states, redaction); visual check in both themes at
desktop and 390 px against a fake-resource server.

## 331. M2-R1-lite: quota failover inside ProductRunner; v2-lite storage protocol superseded (2026-11-24)

Decision: the [v2-lite storage protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) (slices a-e, section 322) is superseded by R1-lite, a fix of the section 271 defect inside `ProductRunner` with no ExecutionStore format change. Why: there is a single owner process, and the owner lock plus the Task lock already serialize all writers; a lost-ack replay of the Run bundle already exists; the v2-lite companion tables mainly protect against raw same-UID database writes, which v2-lite itself leaves unclaimed.

What changed: (1) a profile whose Attempt in the current Run failed with QUOTA is excluded from selection (and, through the selector, its account) until its due time, derived from stored history instead of the in-memory `fresh` variable: reset hint plus `quota_check_delay_seconds` when the hint lay after the failure, otherwise the failure time plus `quota_backoff_seconds`; afterwards the profile is eligible only through a fresh observation, and when nothing else is eligible the existing quota wait takes over with the due time as hint. (2) An observation failure of a RUNNING Task writes the existing observation-retry record, a RUNNING visit returns early while it is in the future, and an Attempt start removes it. (3) A failed Attempt without a reconciliation and without settled invocation evidence raises `RunnerBlocked` instead of being retried as a PROVIDER failure.

Lost, and why acceptable: no durable per-Attempt observed-account record and no durable failover round; exclusion follows `profile_id` and the selector's account key, so the worst case is one extra Attempt that the provider rejects for quota. The attempt-history authority and migration baseline questions of sections 291-292 stay open and are no longer a precondition for R1.

Keep-list check: a crash cannot cause an unauthorized cross-profile retry, because invocation phases (PLANNED, DISPATCHED, RECEIVED), UNKNOWN-outcome parking, the SUBSCRIPTION_INCLUDED billing requirement (METERED is refused, so no paid use) and the Run limits already hold. Regression test: a quota-failed profile is not redispatched while another profile's observation fails.

## 332. M2-W2 offline workflow wiring: slices 2-5 collapsed, no graph (2026-11-24)

Implemented (offline, fake Roles only): canonical artifacts and deterministic identities (`contracts/reviewer_artifacts.py`: review request, cross-Role handoff, REVIEWER_ROLE report, diagnostic; timestamp-free bytes, canonical-only decoders, one artifact ID per kind and round, the same ID with other bytes is refused); a pure state derivation (`core/reviewer_derivation.py`) that rebuilds the slice 1 state only from the Task head, the Run bundle, the pinned snapshot, invocation records and verified artifact bytes, maps every contradiction (including `ContradictoryEvidenceError`) to a RECOVERING Task and takes the author of a result or verdict from the Role of the stored Step's pinned Agent; the cross-Role handoff writer (`core/reviewer_handoff.py`): one compare-and-swap Run-bundle write appends the handoff ArtifactRecord and exactly one PENDING target Step, an exact replay after a lost ack returns that Step, a conflicting handoff raises; and the role-boundary outcome in `ProductRunner` (`core/product_runner_workflow.py`): a Task whose pinned snapshot holds a `role.reviewer_tester` Agent stays RUNNING through Developer, Reviewer, rework and Reviewer Steps and enters WAITING_FOR_APPROVAL only at the user-review boundary (APPROVE, third REJECT, unchanged result, invalid report), after the PRODUCT closure preconditions are checked; dispatch is refused from WAITING_FOR_APPROVAL and while a review decision is stored. A Task without a Reviewer Agent keeps the unchanged single-Step path. Limits stay 3 Reviewer rounds and 2 Developer rework returns, and the user review is the only closure.

Not implemented, on purpose: the LangGraph workflow and checkpoint projection (slice 6, a separate later decision); live dispatch and Role activation (slice 7: only the refusal exists, no Reviewer Step is created while no pinned Reviewer Agent is permitted by the catalog, and a non-fake adapter still needs a non-TEST_ONLY snapshot); no ExecutionStore format change and no companion tables (R1-lite, section 331): workflow facts live in Run Steps and Attempts, ArtifactRecords and the Task validation references.

A01 note: this Product path is driven by the existing runner loop, not by a LangGraph graph. The owner has not yet decided whether to amend ADR A01 for it.

Deviations from the proposal: (1) the Task validation reference of a handoff is declared after the Run write (the Task store accepts a reference only for an artifact already in the Run history), and a crash between the two is repaired on the next visit; (2) `created_at` of workflow artifacts comes from the producing Step, not the clock, so a retry rebuilds the identical record; (3) a quota SWITCH inside a cross-Role segment is kept, so `DeveloperResultFact.origin_step_id` names the handoff target Step when a successor produced the rework result; (4) a pinned snapshot containing a Reviewer/Tester Agent gets effective minimums of 6 Steps and 8 model turns; Project settings remain unchanged, and other Tasks keep their configured limits; (5) the Reviewer returns one JSON object as its final message and the runner validates it against the stored request.

Checks at the time: ruff, ruff format, mypy on the touched files; `tests/unit/test_reviewer_workflow.py`, `test_product_runner.py`, `test_product_closure.py` (3 known failures, later resolved in section 339), review API suite, and the new `tests/unit/test_reviewer_workflow_runner.py` (reject-rework-approve, exhausted rounds and unchanged result, lost-ack handoff replay, changed byte refused).

## 333. M2-U3 operating documentation minimum (2026-11-24)

Branch `docs/m2-u3-operating`. README gains "Operating the Product runtime": setup, Codex profile provisioning (terminal login, observe, verify, state meanings), owner START/STOP as the operator supports them, Product Task actions through the UI and API, RECOVERING, and current limits. Documentation only; no code, tests or live provider calls. M2-U3 stays open: workflow UI acceptance and unknown-effect reconciliation are not implemented. Checks: documented commands and routes compared with source; `--help` outputs, a `codex-profile observe` on a scratch root (ABSENT) and an operator START/STOP round trip on a scratch root were run locally with no provider; `verify` was not run. ASCII and `git diff --check` at commit.

## 334. M2-S1c own token refresh keeps ELIGIBLE (2026-11-24)

Branch `feat/m2-s1c-own-refresh`. Engineering decision of the lead, 2026-11-24, owner delegated technical decisions. After a Task, quota or verifier child exits while the Harness still holds the profile lock, `reconcile_own_refresh` re-inspects `auth.json` metadata: a safe change (regular file, owner-only mode, single link, Harness owner) with the account-hash check intact (observed equals catalog hash where both exist) moves ELIGIBLE to ELIGIBLE with the new identity and reason `PROVIDER_REFRESH_OBSERVED`; an unsafe file or a hash mismatch quarantines. `verify_authentication` applies the same rule at its post-verifier recheck, so one `verify` suffices. A change found at the gate outside the Harness's own lock window still quarantines. Tradeoff: a same-UID writer inside the Harness's own lock window is not detected; account identity is enforced by the hash comparison instead of inode and mtime. The catalog hash is now passed to the quota settings (runner) and the verifier exposes its observed hash; the `codex-profile` CLI has no catalog, so its `verify` skips the hash check. Offline only; the profile-disabled-after-refresh limits of sections 325 and 329 are removed. Checks: focused ruff, mypy and pytest (eligibility, profile commands, profile home, quota, adapter, developer adapter, local operator); three new tests and one updated test.

## 335. M2-U3 Product owner operator START/STOP path (2026-11-24)

Branch `feat/m2-product-owner-operator-path`. The local operator now exposes Product-specific `product-runtime-start`, `product-runtime-stop`, and `product-runtime-inspect` commands over existing Product resources. START defaults to `FIXED_FAKE_V1`; `--live-codex` is accepted only for Product START and selects the pinned live Codex composition. The exact immutable command request and selector must be reused after an unresolved response. Checks: `tests/unit/test_local_operator.py` (27 passed), scoped Ruff lint/format, mypy on the changed operator module, and `git diff --check` passed. The added tests exercise CLI parsing and fake/live selection through a fake controller and project an unknown Product head; no Product Runtime, Task, live provider, model turn, or account action was started. The attempted `uv run --locked pytest ...` could not download a locked dependency because sandbox DNS was unavailable; focused checks used the existing Python 3.13.12 environment. This is an operator path only; live admission, P3 containment/recovery, Product UI controls, and unknown-effect reconciliation remain open.

## 336. M2-U3 stopped-owner Product Attempt reconciliation operator (2026-11-24)

Branch `feat/m2-product-reconcile-operator`. The local operator adds `product-attempt-reconcile` for one exact UNKNOWN Attempt, using an explicit USER reason under the Product owner lock. It requires a cleanly STOPPED owner and absent/different-identity owner process. FIXED_FAKE_V1 uses its no-process boundary; CODEX_PROCESS_BOUND_V1 reuses the existing exact process-use recovery port to require fresh PROVEN_EMPTY evidence, and refuses an active/unknown scope without stopping it. No Runtime start, `run()`, Task dispatch, live provider, or model turn occurs; the Task remains RECOVERING after the decision. README and local operator documentation describe the request and limits. Checks: `tests/unit/test_product_attempt_reconciliation.py` (2 passed), scoped Ruff lint/format, mypy on the operator, helper and test, and `git diff --check`; no real Product resource or Task was used. M2-U3 remains open for UI/API support and broader workflow acceptance; this command does not reconcile an earlier Runtime generation.

## 337. M2-W2 effective limits for pinned Reviewer/Tester Tasks (2026-11-24)

Reviewer workflow Tasks whose pinned snapshot contains a `role.reviewer_tester` Agent now get effective minimums of 6 Steps and 8 model turns. Project catalog settings remain unchanged; Tasks without that Agent keep their configured limits. A focused fake workflow check completes all three Reviewer rounds from stored limits of 4 Steps and 4 turns. No live provider or Task was used.

## 338. Pytest per-test timeout (2026-11-24)

Added `pytest-timeout` 2.4.0 to the dev group and locked it. Pytest enforces 120 seconds per test. The 180-second override for the combined three-round and unchanged-result workflow test was later removed after test consolidation; see section 340. The marked combined test passed before consolidation (1 test, 145.64 seconds). No live provider or Product Task.

## 339. Repair stale closure and publication race fixtures (2026-11-24)

Three closure tests attempted to rewrite terminal Run or Attempt facts after persistence; the ExecutionStore preservation contract now rejects those writes first, so the cases assert that conflict instead. Two artifact-publication F1-window fixtures attempted to append a PENDING Step and Attempt in one write; they now perform the valid Step write followed by the Attempt write and retain the intended race. `uv run --locked pytest -q tests/unit/test_product_closure.py` passed 59 tests and `uv run --locked pytest -q tests/unit/test_artifact_publication.py` passed 77 tests. Ruff lint/format, mypy on both test files, `git diff --check`, and ASCII diff checks passed. No source behavior changed or live action occurred.

## 340. Consolidate Reviewer workflow runner coverage (2026-11-24)

Removed the duplicate three-round Task from the combined regression. The minimum-limits runner test verifies six Steps/Attempts and WAITING_FOR_APPROVAL. The separate unchanged-result runner test verifies that the runner creates no extra round and that a user REJECTED decision closes the Task as FAILED. The existing reject/rework/approve runner test still verifies closure as COMPLETED. The 180-second override is no longer needed. The two focused tests passed together under the 120-second per-test default (2 passed in 83.02 seconds); scoped Ruff, format, mypy and diff checks passed. No live provider or Task was used.

## 341. M2-S1c offline credential boundary regressions (2026-11-24)

Added focused fake/disposable tests proving the owner quota eligibility gate and the Task and quota
launch-identity confirmations refuse before provider spawn or quota use. Checks: the three focused
tests passed; touched-file Ruff lint/format and mypy passed. No live provider, model turn, or Task was
used. M2-S1 live admission remains open.

## 342. M2-U3 process-bound Attempt reconciliation offline (2026-11-24)

An offline command-path regression drives a fake-provider UNKNOWN Attempt through the stopped-owner process-bound reconciliation command and the real ProductRunner over disposable SQLite/git state. A fake systemd/process-use recovery seam supplies exact PROVEN_EMPTY evidence. It exposed and fixed a post-write check that treated an unset ProductProjection.task_state as the durable Task state; the command now verifies the persisted Task remains the same RECOVERING Product Task and Run. Four focused tests, Ruff lint/format, scoped mypy and `git diff --check` passed. No live Product Runtime, provider, systemd observation, or model turn was used; live process containment and P3 acceptance remain open.

## 343. M2-U3 fixed-fake Product operator START/STOP offline (2026-11-24)

An isolated operator subprocess started the fixed-fake Product owner over disposable existing resources, confirmed the persisted basis was `FIXED_FAKE_V1` and both Project Task pages were empty, then stopped it successfully with the owner lock available. The full local operator test file passed (28 tests), including this round trip; focused Ruff, format, mypy and diff checks passed. No Task, provider, or model turn was used. This exercises the operator/controller path, not broader Runtime recovery acceptance.

## 344. Product infrastructure-only root provisioning checkpoint (2026-11-24)

Added explicit `product-runtime-provision` for an absent state-root target. It creates the ten empty current-format stores, owner lock and fixed shared directories in private staging, validates them, and atomically publishes without replacing a target. It creates no manifest, Project/catalog bindings, Role, Agent, profile, credentials, Task or provider settings; the response says `ready_for_start: false`. Four focused operator tests cover empty provisioning, existing-target refusal, injected pre-publication cleanup, and refusal to replace a target created before publish. Product START still needs separately approved catalog and manifest setup.

## 345. M2 process-bound resource binding by Runtime basis (2026-11-24)

Resource validation now selects eligible Project Agents from the explicit START launch basis; reopened resources fall back to the persisted owner basis, and paths without either remain `FIXED_FAKE_V1`. Startup passes its exact launch basis into composition. A disposable Codex-only Project regression opens through the fake Codex fixture, while the existing Codex-config-pinned test still confirms fixed-fake composition stays fake. Focused tests: 2 passed; touched-file Ruff lint/format and diff checks passed. No owner, Task, live provider, or model turn was run.

## 346. M2 pre-owner Product API queue composition (2026-11-24)

The queue-only Product API can compose before the first owner when a Project enables a supported fake or Codex Agent. This provider-neutral binding mode selects no Runtime execution basis; the resources retain the fake adapter, and dispatch still requires a separately selected START basis. When an owner exists, its persisted basis remains authoritative. A disposable Codex-only API composition regression passed and confirms the composed runner still creates a FakeProviderAdapter. The first START path was inspected: the controller registers the selected basis, then the child resource factory validates Agent membership against that exact launch binding before claim; no separate pre-registration Agent check was found. Focused API tests passed; broader Runtime and Task behavior were not run.

## 347. M2 dormant offline Developer control wiring (2026-11-24)

Only exact `ProductOfflineComposition` can supply the optional Developer control setting to process-bound Codex runner composition. It requires explicit Project/snapshot policies and an absolute binding-root path, and the setting is constructed with the current Product catalog. The private in-process `start_product_runtime` fixture exercises this settings wiring; `product_offline_owner_process` constructs a fresh default composition and does not transport policies through its subprocess boundary. Empty/default composition and the live path keep `developer_control=None`, preserving the existing Developer refusal. Tests use one explicit default-deny file policy and an empty temporary ledger, verify binding to the actual generation catalog and no ledger mutation, and do not select a Role, dispatch a Task, or start a provider process. Focused startup and refusal tests, Ruff, format and mypy passed.

## 348. M2 Product repository settings operator (2026-11-24)

Added explicit `product-repository-save/read` commands for an existing, current-format Product root with matching `PRODUCT_DISPATCH` Runtime identity. The catalog opens existing-only and repository writes use its settings-revision CAS. The owner can stage a roleless Project through `project-save` and read it back, then stage/read repository settings. This does not inspect the checkout, create snapshots or a manifest, add/approve Roles, add Agents/profiles, store credentials, or start a provider; the root remains not start-ready. Focused operator/catalog tests passed; touched-file Ruff and mypy checks passed. No Task, provider, or live action was run.

## 349. M2 disabled Product Profile catalog staging (2026-11-24)

Added `product-profile-stage/read` for an existing Product root. Stage/read require `enabled=false`, `allow_credit_use=false`, no `credential_ref`, and no `account_id_sha256`; catalog CAS is reused. The operation persists only the catalog record and does not inspect/create `profiles_root_ref`, touch auth files or credential state, observe quota, add a Role/Agent, create a snapshot/manifest, or start a provider. The Profile cannot be selected while disabled; the root remains not start-ready. Focused operator/catalog tests and touched-file Ruff/mypy checks passed. No Task or provider action was run.

## 350. M2 passive Developer policy snapshot pin (2026-11-24)

Added an optional `developer_tool_policy_sha256` snapshot field, omitted from serialization when absent so legacy snapshot, provenance and nested bundle digests remain byte-compatible. Snapshot construction accepts only an explicit typed policy whose Project/snapshot IDs match and whose selected catalog set contains the approved PRODUCT Developer v1 Role and PRODUCT Agent. The policy digest is included before provenance is computed; it confers no activation, grant or execution authority. Focused snapshot tests, Ruff, format, scoped mypy and diff checks passed. Only disposable offline catalog/configuration state was used; no Role activation flow, Task or provider process was run.

## 351. M2 passive Developer policy source configuration (2026-11-25)

Added a strict inverse for canonical `DeveloperToolPolicy.policy_json` and an optional `developer_policies` list to owner-controlled provider settings. The decoder preserves integer versus float timeout representation, rejects duplicate/unknown fields and scalar coercion, caps entries at 32, and rejects repeated Project/snapshot identities. Parsed policies are retained as typed settings only; no DeveloperControlSettings, Role approval, grant or live/provider path is wired. Focused codec/settings tests, Ruff, format, scoped mypy and diff checks passed. No Role activation, Task or provider process was run.

## 352. M2 read-only Product preparation status (2026-11-25)

Added `product-preparation-status` for a selected Project on an existing Product root. It reports Project/repository facts, selected Profile fields without secret references or paths, enabled Role and Agent approval facts, and manifest binding state. Snapshot discovery remains unchecked. Configuration reads use an existing-only, read-only SQLite open pinned to the validated file identity; a disappeared/replaced file is refused without creation or migration. It does not inspect Profile homes or auth state; startup readiness always remains `NOT_ASSESSED`. Focused status/race tests and touched-file Ruff/mypy checks passed; no provider or Task action was run.

## 353. M2 exact Developer policy admission pin (2026-11-25)

Developer policy selection and direct broker lineage validation now require the policy SHA-256 to match the snapshot pin; absent and mismatched pins refuse before catalog restriction reads, adapter construction, workspace access, or retained binding setup. Non-Developer selection is unchanged. Focused private offline-composition and direct broker tests cover absent, mismatched and exact pins without dispatch. Ruff, format, scoped mypy and diff checks passed. No provider process or Task was run.

## 354. M2 create-only Product manifest operator (2026-11-25)

Added explicit manifest save/read for an existing Product root. Save requires the CLI-matching Runtime ID, an existing Project with the Role already enabled, and its latest approved PRODUCT catalog revision. It writes no Project or catalog records and atomically publishes only an absent `product-runtime.json`; exact retry is unchanged and conflicting existing content is refused. Product START remains authoritative for complete resource and basis validation. Focused tests use disposable synthetic approval facts without invoking Role approval, check byte preservation and concurrent no-replace publication, and perform no provider or Task action.

## 355. M2 dormant Developer grant rechecks (2026-11-25)

Developer controls now require an explicit synchronous current-policy digest reader keyed by Project/snapshot. Selection and broker admission reject absent or changed policy; broker action checks repeat the exact digest alongside current Role restrictions, including after command input copying and before any cached output. Cached success, failure, and ambiguous results are rechecked, with action and ambiguity evidence preserved on denial; cancellation during the drained recheck propagates and withholds output. The private offline fixture requires this reader; live Product Runtime composition remains unwired. Offline tests cover policy change during command preparation, no command dispatch/workspace effect, failed-command output refusal, and cached-read cancellation. Focused tests, Ruff, format, scoped mypy and diff checks passed. No provider process or Task was run.

## 356. M2 Developer approval provenance pin (2026-11-25)

Developer admission now uses `require_product_snapshot` to verify exact snapshot provenance and pin its PRODUCT Developer approval event, refusing any TEST_ONLY Role or Agent. Current stored Role approval and profile restriction approval must equal that event at selection, broker setup, each live action boundary, and before cached output; a later reapproval cannot authorize an old snapshot. Approval can still change after the final check, so this is not an atomic revocation fence. Developer tool tests use a synthetic read-only catalog with fixed provenance and simulated current facts; no Role approval mutation is needed. Offline tests cover exact snapshot bytes, TEST_ONLY Agent refusal, changed approvals at selection, broker setup, live effects, and cached output. Focused tests, Ruff, format, scoped mypy and diff checks passed. No provider process or Task was run.

## 357. M2 Product snapshot build/read operator (2026-11-25)

Added explicit Product snapshot build/read for an existing Project. Build wraps the existing catalog builder, requires selected existing PRODUCT Agents with approved Roles and enabled Profiles, and may write a Project revision, snapshot provenance and snapshot. Read returns a snapshot only after exact provenance verification. The builder checks a pre-existing snapshot key before its first provenance write. A Project CAS race after the provenance write can still leave an immutable orphan that conflicts on retry; the operator docs describe inspection and using a new ID for changed facts. Focused disposable operator/builder checks passed; no Role approval API, Profile enablement, auth access, provider or Task was used.

## 358. M2 offline settings-backed Developer policy reader (2026-11-25)

Added an immutable reader that holds one provider-settings loader and pinned observation. Every exact Project/snapshot lookup revalidates that observation before returning its original policy digest; unknown keys return no digest and changed, removed, invalid, symlinked, or atomically replaced files deny without adopting new settings. Only explicit private `ProductOfflineComposition` test injection uses it; no live Runtime generation or operator wiring exists. Offline tests cover exact/unknown keys, repeated revalidation, source changes, byte-identical replacement and no adoption. Focused tests, Ruff, format, scoped mypy and diff checks passed. No Role activation, provider process or Task was run.

## 359. M2 explicit Developer policy digest pin in Product snapshot operator (2026-11-25)

Snapshot build accepts an optional expected Developer policy SHA-256 as explicit opt-in. When supplied, the operator safely resolves the exact Project/snapshot policy from provider settings using the existing strict codec, verifies the digest and revalidates the settings observation before builder writes; omitted digest leaves the snapshot unpinned. The settings read and snapshot writes are not atomic: a settings change after revalidation may leave an explicitly requested historical digest in the snapshot. The runtime Developer grant gate refuses absent or changed current digests, but Product live composition does not wire that gate. The output returns only the digest, not policy/settings content, and creates no grant or Role activation. Focused temporary-state tests cover opt-in, omission, mismatch, malformed digest and no policy text output; no provider or Task action was run.

## 360. M2 offline Developer ledger root pin (2026-11-25)

Newly provisioned roots include an empty private `developer-tool-bindings` directory with exact mode 0700. Existing roots inspect it without creation; when present, parent and child bind its physical metadata in tagged resource digest v5 independently of grants. Absence preserves exact legacy v4 digest bytes. Private offline Developer settings sourced from pinned resources use this fixed path, and broker permission checks revalidate its identity after awaited catalog/grant reads at permission boundaries, including after command input copying and before cached output. Older explicit offline fixtures without a pin retain supplied-path behavior. Focused parent/child, startup, provisioning and no-dispatch tests pass; no Role activation, provider, or Task action was run.

## 361. Resource-backed offline Developer controls and pre-observation admission (2026-11-25)

Private offline fake compositions can build Developer controls from pinned Product resources through an explicit opt-in; the opt-in cannot be mixed with explicit fixture inputs. The Codex composition now exposes a candidate admission hook that runs the same exact pinned-policy check as the adapter factory before `select_agent` observes quota, so an unpinned Developer candidate is refused with the existing `CodexRoleEnforcementUnavailableError` and zero quota observations. Checked offline only: focused offline-control, selection and Codex product-runner tests, ruff and mypy; the Codex product-runner test uses the disposable fake app-server. No live provider, Codex quota read, model turn or Task was run. Non-Developer candidates are unchanged; a Developer candidate without a pin now aborts the selection round when reached, instead of only after its observation.

## 362. M2-U2 Codex profile account operations (2026-11-25)

Branch `feat/m2-u2-account-operations`. `POST /api/v1/product/codex/profiles/{profile_id}/` actions `observe`, `verify`, `login`, `disable` and `credit-use` back the Codex profiles page controls; the GET status shows per-profile `actions` availability with fixed reason codes. `observe` reuses the owner primitives under the profile lock. `verify` runs the existing non-turn check through an injected verifier factory; `serve` composition passes the existing `default_verifier_factory`, and the action is refused when no factory is composed. `login` only returns the exact terminal command through a login port; the production port starts no process. `disable` is refused while the profile lock is held, while the recorded Runtime owner is active, or while a changed auth file is unreconciled. Credit use can only be turned off: enabling is refused because the Spending Guard is not implemented (M2-02). Remove is not implemented: the catalog has no delete, Agents and snapshots reference profiles, and local auth-file removal is unsupported by the secret protocol. Quota provenance stays unknown; no quota observation is stored. Tradeoff: disable is the only retirement action. Checks: focused pytest (357 passed across the Codex profile, credential, Product task submission and UI shell suites), ruff and mypy on touched files; the browser check ran light and dark at 1280 and 390 px against a disposable fake-resource server (observe exercised; refusals shown). Not run: live verify, login, provider calls or any model turn. Open: create-profile, re-enable, remove, quota observation storage, duplicate-account bucket handling.

## 363. M2 pinned live Codex composition derives Developer controls (2026-11-25)

`ProductLiveCodexComposition` (CODEX_PROCESS_BOUND_V1) now builds its Developer control settings from the same pinned Product resources through the existing resource-backed builder. Its grant reader also re-checks the fixed Developer ledger identity before each read, so a replaced ledger refuses before any quota observation or spawn. Admission is unchanged: an exact snapshot policy pin, the approved PRODUCT Role and profile restriction, and a current grant are all still required. Missing policy, missing ledger pin, TEST_ONLY or unapproved Role, changed settings and changed ledger identity refuse with the existing typed errors. Non-Developer Agents, ordinary START (FIXED_FAKE_V1) and the offline opt-in are unchanged; no Role activation or approval path was added. Offline tests start the live composition through `start_product_runtime` with a fake binary and fake manager capture, admit one synthetic approved pinned Developer up to a recording adapter constructor, and refuse unpinned, changed-settings and replaced-ledger cases. Focused offline tests passed (362 passed, 25 source-external installed-wheel skips, unchanged from baseline), with ruff check, ruff format and mypy passing on touched files. Mutation checks confirmed the live-path tests fail when the selector returns None or the ledger wrapper is removed. Nothing live ran: no Codex execution, quota read, model turn, credential access or Task.

## 364. M2-U2 quota observation, re-enable and account bucket display (2026-11-25)

Branch `feat/m2-u2-profile-lifecycle`. The Check login read (`verify`, Product API and `codex-profile verify`) keeps the rate-limit snapshot it already reads and writes the latest one to `<profiles_root>/<profile_id>/quota-observation.json` under the profile lock (atomic replace; fixed schema: availability, billing, reason code, reset hint, window usage percentages and minutes; no account hash, plan, path or credential bytes). Reads never trust the file: missing means no observation, invalid means `RECORD_CORRUPT`. Freshness is computed at read time from `observed_at` with a 15 minute display threshold (`FRESHNESS_WINDOW`); it never gates a Task. Tradeoff: the observation is not tied to the credential identity, so a re-login within the window shows the old reading until the next Check login. `POST .../enable` sets a disabled profile back to enabled with catalog compare-and-set; it is refused unless the credential record is ELIGIBLE (`credential_not_eligible`), refused on a changed auth file, while the profile is busy or while the Runtime owner is active, and it never changes credit use. Status shows `account_bucket.shared_with_profile_ids` for catalog profiles sharing an account hash; the hash is never returned. The runner's own quota readings are still not persisted: that writer needs a hook in `providers/codex/runner.py` / ProductRunner, which this change does not touch, so it stays open. Create-profile and remove stay open. Checks: focused pytest (test_codex_profile_operations_api, test_codex_profile_status_api, test_ui_shell, test_codex_profile_commands, test_codex_profile_home, lock and recovery-lock suites, test_product_task_submission_api: 296 passed; broader `-k codex and (credential or quota or profile or verif)` over tests/unit: 430 passed, 6 skipped), ruff check and format on the repository, mypy on the touched files, `node --check` on app.js. Browser visual check at 390 and 1280 px (light theme) against a disposable fake-resource server; the dark theme was not captured. Not run: live verify, login, provider calls, model turns or any quota read.

## 365. M2-U2 runner quota observation persistence (2026-11-25)

Branch `feat/m2-runner-quota-persistence` from `develop` at `519de53`. The Codex runner's quota observer (`observe_quota` in `providers/codex/runner.py`) now stores each completed read-only rate-limit snapshot as the profile's latest observation, origin `RUNNER_OBSERVATION`, in the existing `quota-observation.json` store. No new read or call path: the record is built from the observer's own result. The write runs inside the observer through an optional `observation_sink` on `CodexQuotaSettings`, called on the scoped and owner paths after the reconcile step and before the profile lock is released, so it is serialized with Check login writes under the same lock. No second lock and no newer-`observed_at` comparison were added. Sink failures are suppressed, so they never change, delay or raise out of the reading. Only version-matched reads are stored; the record has the same fixed fields as CHECK_LOGIN (no account hash, plan, path or credential bytes). The status UI labels the origin ("Check login read-only snapshot" or "Runner observation"). Tradeoff: an UNKNOWN reading (for example AUTH_REQUIRED) from a Task run replaces an earlier reading, as Check login already does. Checks: focused pytest over test_codex_quota, test_codex_runner, test_codex_product_runner, test_codex_profile_status_api, test_codex_profile_operations_api, test_codex_profile_commands, test_ui_shell and test_product_runner: 341 passed; ruff check and ruff format --check on the repository; mypy on the touched Python files; `node --check` on app.js. Not run: live Codex, model turns, quota probes, the full suite and installed-wheel checks (no release).

## 366. M2-U2 create disabled Codex profile (2026-11-25)

Branch `feat/m2-u2-create-profile` from `develop` at `6390602`. `POST /api/v1/product/codex/profiles` takes only `profile_id` and `display_name` (extra fields, including any account hash or enabled flag, are refused). It validates the ID with the OpaqueId rules and the name, refuses an existing catalog ID or an existing home path (`profile_exists`, nothing changed), writes the catalog row with compare-and-set (`settings_revision` 1, `enabled` false, `allow_credit_use` false, no account hash, no credential reference) and then calls the existing `ensure_credential_record` for the 0700 home and the ABSENT record. The response carries the exact terminal login command from the existing login port and `process_started` false. If home creation fails after the catalog write, the disabled row remains and `observe` completes it. UI: an "Add profile" form above the Codex profile list, with the login-in-terminal explanation and the login command shown after creation. Tradeoff: the create path has no profile lock because the catalog CAS decides the single winner. Remove stays open (no catalog delete; Agents and snapshots reference profiles). Checks: focused pytest over test_codex_profile_operations_api (two new tests), test_codex_profile_status_api, test_codex_profile_commands, test_ui_shell and test_product_task_submission_api: 203 passed; ruff check and ruff format --check on control_plane and the touched test; mypy on the touched Python files; `node --check` on app.js; HTTP POST checks against a disposable fake-resource server (201, 409, 400, 422, 403 refusals; home mode 0700); browser check at 1280 px light and 390 px dark through the UI create flow. Not run: live Codex, login, provider calls, model turns or any network access.

## 367. M2 offline status and next gate (2026-11-25)

Offline M2-U2 is complete except profile removal (the catalog has no delete and Agents and snapshots reference profiles). The pinned live composition derives Developer controls from pinned resources and every Developer refusal, including the PROVIDER retry path, precedes quota observation (sections 361, 363). Nothing live ran in this period: no Codex process, quota read beyond fakes, model turn, or login. The remaining M2 cards need the owner: (1) log in the Codex profiles with the terminal command shown on the Codex profiles page, then Read login file and Check login; (2) decide whether the adapter pin follows the installed CLI or the installed CLI is aligned to the pin, since they differ on this host (the live adapter refuses on a mismatch); (3) authorize a bounded M2-S2 live check by naming the accounts, the maximum model turns and the stop conditions. Until then S2, Developer activation (T2) and the first real Task stay closed.

## 368. M2 remove the Codex CLI version pin (2026-11-25)

Branch `feat/m2-remove-cli-version-pin` from `develop`: S1 `codex-profile verify --codex-binary`, S2 live START path, S3 fixtures and docs. By owner decision there is no CLI version pin: the observed `initialize.userAgent` version is recorded for audit and never refused; `codex_binary` comes from the owner's provider settings, is resolved once to its real path and must be an owned, non-group/other-writable executable. Legacy `cli_version` keys still load. Known risk: if the CLI updater removes an old release directory while a generation is live, launches and recovery refuse until restart, because the capsule pins the resolved path and its SHA-256. Nothing live ran.

## 369. First owner-authorized live verify of a Codex profile (2026-11-25)

With the owner's explicit authorization (observe and verify only, profile `codex-home`, no model turns), `codex-profile observe` moved the profile to PRESENT_UNVERIFIED and `codex-profile verify --codex-binary <owner binary>` returned SUCCESS and ELIGIBLE (reason PROVIDER_REFRESH_OBSERVED: the provider refreshed its own token under the held profile lock). The read-only snapshot reported availability AVAILABLE, subscription-included billing, 0 percent of the 5-hour window and 53 percent of the weekly window used. This was the App Server `initialize`, `config/read`, `account/read` and `account/rateLimits/read` exchange only: no thread, no model turn, no login. The other profile was not touched. Evidence for M2-S2 stays partial: no Task, isolation, cancellation or process-containment claim is made by this check. The next gate is the owner's separate go-ahead for bounded model turns and a prepared Product root.

## 370. Owner-selected supervisor modes (2026-11-25)

The [engineering team design](ENGINEERING_TEAM_AND_SDLC.md) describes Luna, Terra and Sol supervisor modes, mixed GPT and Claude worker assignments, and the evidence for choosing among them. The modes are design guidance pending separate product Role decisions and Runtime work.

## 371. First live Developer Task on the Product path (2026-11-25)

Owner-authorized live run (profile `codex-home`, subscription-included Plus, no credits; quota use authorized up to the 5-hour window). A Product root was provisioned at `~/.local/share/agent-harness/product` for Project `project.agent-harness` (a dedicated clone of this repository, base `develop`), Developer v1 was activated in its catalog, and `product-runtime-start --live-codex` ran eight owner generations. Task `task.submission.cb36485d...` (snapshot `snapshot.agent-harness-2`) completed: the Developer edited `docs/roles/developer.md` through the mediated tools, ran `ascii-check`, the runner committed the checkpoint and the reviewed result was APPROVED (merged as `e10493a`). Four live defects were found and fixed with regression tests: dynamic tool calls without `itemId` from the current CLI (`979c4bc`); sparse `account/rateLimits/updated` notifications with a null plan stopping healthy turns (`3fdca11`, spending-guard merge contract, independent review ACCEPT); Task worktrees inheriting the operator's umask 002 and failing the workspace file policy (`7516666`); and the process-bound supervisor reading app-server lines at the asyncio 64 KiB default (`41f947c`). Owner configuration fixes: `env_binary` must be a canonical single-link executable (`/usr/bin/env` is a uutils multi-call symlink here; `/usr/bin/gnuenv` is used), and the Developer policy must allow reading the instruction files the Project tells it to read. Open: the Developer read tool returns at most 64 KiB and writes whole files, so large files are not editable yet; the live child discards stderr, so failures are invisible without a wrapper; Tasks 2, 4 and 5 stay RECOVERING because `product-attempt-reconcile` cannot prove emptiness for older-generation process uses (`ProcessUseRecoveryError`); `codex-work` verify returned METERED (credits present, weekly quota exhausted) and is quarantined; `GAP` operator steps (provider settings, Agent creation, profile enable outside the API, per-Project directories) still need helpers.

Rework records for this run (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Setup runbook (Sonnet worker). Expected: its read-only live preflight proves the root can START. Observed: the START child died in recovery capsule capture on `env_binary` (`/usr/bin/env` is a symlink to a 116-link multi-call binary); the preflight never applies the capsule's canonical single-link executable rule, and the cause was visible only after wrapping the child to keep its stderr. One change: proposed, not made - the setup readiness check applies the same executable rule as capsule capture. Next comparable result: pending (next Product root setup).
- Lead background wait. Expected: the wait returns when the Task leaves RUNNING. Observed: the poll matched a wrong Task ID suffix and ran about 45 minutes after Task 3 had FAILED, until the owner asked. One change: a watcher that exits on any Task or owner state change, owner process exit or a 10-minute heartbeat, matching the full Task ID. Next comparable result: helped - every following wait (Tasks 4 to 8) returned at the first state change.
- Developer instructions and policy. Expected: the Developer completes the documentation Task under the snapshot-1 policy. Observed: the Project instructions require reading `AGENTS.md` and `CLAUDE.md`, the policy denied both, and Task 7 stopped and asked for access. One change: the snapshot-2 policy allows reading those two files; Task text and code unchanged. Next comparable result: helped - Task 8 with the same text completed and was approved.

## 372. Live Developer use and recovery fixes after a host reboot (2026-11-26)

Owner-authorized continuation on `codex-home` (owner generations 9 to 13). The Developer completed four more documentation Tasks through the live owner, all reviewed and integrated: the handoff remaining gates (`e4e7440`, `c0f5a09`), the Codex profiles operator bullet near README line 1169 (`2f23885`), the README current-limits sentence (`e525d80`) and the child log paragraph in LOCAL_OPERATOR (`67e67da`). Changes merged with focused tests and, for the protective boundaries, independent Opus review: Developer `harness_read_file` line windows and `harness_replace_in_file` exact replacement (`cd8efd8`); the owner child's stderr kept per START in `<state root>/child-logs/` with a diagnostic tail in the START response (`2db3855`); a busy store during submission reconciliation retried on a later visit instead of RECOVERY_REQUIRED (`cfee216`); `product-attempt-reconcile` and the owner's abandoned-generation recovery now locate an Attempt's process use in its own earlier generation, prove it empty by a host boot change or by fresh observation in the same boot, and treat a capsule profile without process-use records as empty (`b0f24f9`, `14a3284`, review ACCEPT); the stale manifest operator tests were repaired (`630617b`). Live evidence: the host rebooted at 06:49 and cleared the session scratchpad; owner generation 11 then failed on a transient `database is locked` and generation 12 START was refused as recovery-fenced; after the fixes generation 12 recovered generation 11, the three Tasks left RECOVERING since 2026-11-25 were reconciled and then CANCELLED, and the root is clean. Live operator helpers now live in `scripts/live/` and request files in `~/.local/share/agent-harness/live-requests/`. Open: the Developer command policy still has only `syntax-check` and `ascii-check`; setup steps without operator commands; `codex-work` stays quarantined while its account holds credits.

Rework records (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Setup runbook record from section 371, update. One change made: the owner child's failure reason is kept and returned by START (`2db3855`), instead of the proposed executable rule, which is still open with the operator setup commands. Next comparable result: helped - the generation 12 refusal and the generation 11 failure were each read from the child diagnostics in one step.
- Session helpers. Expected: live helpers and request files survive the session. Observed: the reboot cleared the scratchpad, including the helpers and the START/STOP request files that a retry must reuse. One change: helpers moved to `scripts/live/` and requests to a durable directory. Next comparable result: pending (next reboot or new session).
- Developer link to section 371. Expected: an anchor link. Observed: the 64 KiB read cap hid the heading, so the model wrote a text-fragment link (Task 9). One change: line-window reads. Next comparable result: helped - Tasks 10 and 11 read and edited past 64 KiB and kept exact anchors (Task 10's anchor was also given in its brief).
- Watcher contention. Expected: observing a live run does not change it. Observed: a 15 s Task-list poll coincided with an owner write in the rollback-journal Task store, the write hit `database is locked`, and the owner went RECOVERY_REQUIRED. Changes: the owner retries a busy submission reconciliation (product) and the watcher polls every 60 s (procedure); two layers changed at once, so attribution is limited. Next comparable result: pending.
- Setup readiness rule (record from section 371). The proposed change is now made: `product-provider-settings-save` and `product-provider-policy-add` refuse executables that capsule capture would refuse, through one shared rule (section 373). Next comparable result: pending (next Product root setup).
- Lead acceptance of the child-log branch. Expected: the focused checks cover every test file that asserts on the changed behavior. Observed: only the operator tests were run; `test_product_runtime_resource_factory.py`, which asserted the old child stderr, failed after the merge until `f833923`. One change: before merging, grep the tests for the changed messages and fields and run every matching file in full. Next comparable result: pending.
- Worker briefs and the shared stash. Expected: workers set work aside with temporary commits. Observed: two workers used bare `git stash` in shared-stash worktrees (no damage found). One change: later briefs state the rule explicitly. Next comparable result: pending.

## 373. M2 operator commands for the Product root setup gaps (2026-11-26)

The five setup steps that needed ad-hoc helpers in section 371 now have operator commands: `product-provider-settings-save` and `product-provider-policy-add` (create-only 0600 settings file; digest-CAS policy append; both refuse executables that recovery capsule capture refuses, through the shared `capture_executable_identity`), `product-agent-save` (catalog revision CAS with readback) and `product-profile-enable` (the Product API enable code path). `product-repository-save` now also creates or verifies the Project directories (0700). Tradeoff: the policy-add digest check and the rename are not one atomic step; a second writer in that window is detected by re-reading file identity just before the rename, which is enough for a single local owner. Tests: `tests/unit/test_operator_gap_commands.py`. See [LOCAL_OPERATOR.md](LOCAL_OPERATOR.md).

## 374. Developer checks with ruff and mypy, and Developer Tasks 13 to 15 (2026-11-26)

The command sandbox now mounts owner-named read-only runtime roots besides `/usr`, `/lib` and `/lib64`: strictly under `<home>/.local/share/agent-harness/runtimes/` or `/opt/`, with the root and every ancestor owned by root or the owner and not group or other writable, and a tree without credential store names, sockets, FIFOs, device nodes or other mounts (`dbb7683`, `7dfbd57`). Independent Opus review of the first version found two real defects (a socket under a root is reachable through a read-only bind, so a gpg or ssh agent directory was accepted; a name denylist missed keyrings, NSS and docker stores); both were fixed with the parent allowlist and the special-file refusal, and the re-review accepted. The owner toolchain at `~/.local/share/agent-harness/runtimes/agent-harness-checks` (Python copy, venv with ruff and mypy, `bin/ruff-check`, `bin/mypy-check`) is pinned in the `snapshot.agent-harness-3` Developer policy; snapshot-3 holds only `agent.developer` because snapshot build requires every Agent's profile to be enabled. Owner generation 14 ran three Developer Tasks on `codex-home`, each reviewed with the affected test files, ruff and mypy and integrated: `product-provider-settings-read` (Task 13), fixed `data.refusal` codes for catalog enablement refusals such as `PROFILE_NOT_ENABLED` (Task 14), and the verify `observed_billing` field (Task 15). The Developer ran `ruff-check` and `mypy-check` itself; pytest is not in its command policy, so the lead runs tests at review. Each Task took two to three minutes. For up to a minute after a Task reached WAITING_FOR_APPROVAL, the in-process review answered 409 `review_busy` or 503 `product_review_unavailable` while the live owner still held the Run; `scripts/live/api.py` now retries a review POST. `codex-work` verify at 12:2x: team plan, buckets report `workspace_member_credits_depleted`, classified METERED, kept QUARANTINED until a check after its weekly reset. At 13:36, after the reset, verify returned SUCCESS and ELIGIBLE with `observed_billing` SUBSCRIPTION_INCLUDED; the profile was enabled and `snapshot.agent-harness-4` (Project revision 5) pins both `agent.developer` (codex-home, priority 0) and `agent.developer.work` (codex-work, priority 1) with a policy whose syntax and ASCII checks print labelled file and error counts. Owner generation 15 ran Tasks 17 and 18 on it: a full offline run (5034 unit tests plus the top-level files) had found three tests failing since 2026-11-11 because their fixtures appended Steps or Attempts in ways the store has refused since `64d19ab`; the Developer rewrote the fixtures into store-valid histories without running pytest, and all three pass at review (`71d4394`, `4c9958f`). Task 16 added the Developer checks to README current limits. The offline suite is now green apart from `tests/live`.

Rework records (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Lead sandbox change. Expected: the owner-root checks keep credential material out of the sandbox. Observed: review found socket and credential-store gaps before any live use. One change: an allowlist of parents instead of relying on a name denylist. Next comparable result: pending (next boundary widening).
- Developer check output. Expected: the Developer reports check results accurately. Observed: `syntax-check` and `ascii-check` print `files_ok 0` (the error count), and in Tasks 13 and 14 the Developer reported that they processed 0 files. One change: the snapshot-4 policy prints the checked file count and the error count with labels. Next comparable result: helped - in Tasks 17 and 18 the Developer reported the checks as passed without the 0-files misreading.

## 375. Owner idle load and review contention fixed on codex-work (2026-11-26)

At the owner's request the afternoon runs moved to `codex-work`: `snapshot.agent-harness-5` (Project revision 6) pins only `agent.developer.work`, and owner generations 16 to 23 ran Developer Tasks 20 to 23 on that account. Reviews kept failing for minutes after a Task reached WAITING_FOR_APPROVAL. Diagnosis on the live owner (`scripts/live/start_diag.py` now dumps every thread's stack on `kill -USR1`, since ptrace is not available on this host): the idle owner used a full CPU because each 0.25 s turn listed every Task twice (scheduler RUNNABLE lane and `due_quota_waits`) through `list_project_tasks`, which replays and cross-validates the complete history of each Task (4.7 s for 21 Tasks), so a review commit timed out on the Task store's 1 s busy timeout. Fixes, each written by the Developer and reviewed with the affected test files: busy Task store during review answers retryable 409 `review_busy` (Task 20); discovery uses a new `list_project_task_heads` that reads only each head receipt (0.005 s instead of 5 s, same keys and states; Task 22, with a lead fix to one test that still patched the old method); the cancellation reconciler remembers in memory the requests whose Task is already terminal instead of reloading those Tasks every turn (Task 23). After the fixes a review succeeds on the first try with the owner live, and idle owner CPU fell from about 100 percent of a core to about 6 percent. Tasks 19 and 21 updated LOCAL_OPERATOR (settings-read digests, enabled-profile rule, review retry). `scripts/live/api.py` retries a review on 409 or 503.

Rework records (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Task 22 brief. Expected: existing tests keep passing after the discovery call changes. Observed: one quota-wait test monkeypatched `list_project_tasks`, which `due_quota_waits` no longer calls, so it stopped raising. One change: briefs that replace a call name the tests that monkeypatch it (`grep -rn "setattr(.*<old name>" tests`). Next comparable result: pending.
- Lead review procedure. Expected: a review after WAITING_FOR_APPROVAL goes through within a minute. Observed: it failed for over six minutes on a larger root, and the cause (full-history listing every turn) was visible only from live stacks. One change: the diagnostic START wrapper dumps stacks on SIGUSR1. Next comparable result: helped - the second hot path (cancellation rescans) was found from stacks in one restart.

## 376. Reviewer/Tester v1 activated and running live (2026-11-26)

The owner delegated the activation decision for the Reviewer/Tester Role (M2-W2 slice 7) to the lead on 2026-11-26 ("decision is yours; do it properly; the owner tests at the end"). Design decision: the Reviewer/Tester runs only through the mediated Codex path, with the same per-snapshot pinned Developer tool policy but a read-only session: sandbox read-only, native approvals denied, and only `harness_list_files`, `harness_read_file` and `harness_run_command` (pinned checks in the CommandSandbox on a disposable read-only copy); `DeveloperTools(read_only=True)` refuses write, replace and mkdir before any intent or journal write. Codex admission is fail-closed in the live (Developer-controlled) composition: only the Developer and the Reviewer/Tester with their pinned policy are admitted and the generic workspace-write path is refused; offline fixture compositions keep the generic path. Independent Opus review: ACCEPT. Work, by the Developer on `codex-work` and reviewed by the lead: read-only Reviewer sessions and fail-closed admission (Task 25, with a lead fix narrowing the fail-closed rule to mediated compositions), the final agent message kept after the 64-event progress cap (Task 26, with a lead fix for the boundary message), Reviewer/Tester activation through `agent_harness.roles.developer_activation --role reviewer-tester` (Task 27), the exact tool set per mediated session (Task 28), and a Reviewer report contract without hash echoes in which the Reviewer runs the pinned checks itself (Task 29). Operator steps: activation (actor `user.owner`, approval sequence 1), Agent `agent.reviewer.work` on `codex-work`, policy and `snapshot.agent-harness-6` (Project revision 7) with `agent.developer.work` and `agent.reviewer.work`.

Live evidence: the first Developer to Reviewer Task failed because the plan digest encoded the plan JSON as ASCII and the Reviewer request quoted a Russian Developer report (`UnicodeEncodeError`; fixed with a shared UTF-8 `invocation_plan_digest`, byte-identical for ASCII plans). The retry produced a substantive REJECT that was stored as a MALFORMED diagnostic because the model mis-copied the 64-hex result digest it had to echo, and it rejected only for missing command logs. After Task 29 the next Task completed the full workflow: Developer result, review request, handoff, and a Reviewer/Tester APPROVE report in which the Reviewer ran ruff-check, mypy-check, syntax-check and ascii-check itself and mapped every acceptance criterion to code; the Task then waited for the owner's review. Since `snapshot.agent-harness-7` (Project revision 8) the policy also has `pytest-targets`: an owner toolchain script runs pytest in the CommandSandbox on the targets listed in the git-ignored `tests/.pytest-targets` (at most 20; tests that start bubblewrap, systemd or network cannot run there), and the Project instructions tell both Roles to use it. Its first live use exposed that a tool call longer than the client `server_request_timeout` (60 s) loses its answer and leaves the Attempt ambiguous (Task RECOVERING); the owner reconciled the Attempt as FAILED with `product-attempt-reconcile`, raised `server_request_timeout` to 960 s in the provider settings while the owner was stopped, and the runner's next Attempt completed. Task 31 (Reviewer output ignores unknown top-level keys) then ran end to end: the Reviewer ran `pytest-targets` (8 passed), ruff, mypy, syntax and ASCII checks itself and approved. Task 32 adds a settings rule that refuses a policy command timeout at or above `server_request_timeout`. A Reviewer APPROVE written in Russian was cut at the 4096-byte progress text limit and stored as MALFORMED; Task 33 keeps the turn's last agent message up to 64 KiB (`max_final_message_bytes`), and its own Developer to Reviewer run approved. Owner generation 28 was stopped at the end of the day; the root is clean.

Rework records (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Reviewer report contract. Expected: a model can echo identities exactly. Observed: a 64-hex digest lost 8 characters, turning a valid verdict into a diagnostic. One change: the runner binds reports from its own state and ignores echoes. Next comparable result: pending.
- Check command timeout. Expected: a pinned check may run up to its own timeout. Observed: the client answered dynamic tool calls for at most 60 s, so a 900 s pytest run lost its answer and the Task went RECOVERING. One change: the settings rule in Task 32 plus a 960 s client limit. Next comparable result: pending.
- Non-ASCII provider input. Expected: every plan digests. Observed: ASCII encoding of a pydantic JSON dump crashed on a Russian report. One change: UTF-8 digest helper shared by runner and adapter. Next comparable result: helped - the retry ran the Reviewer without the crash.

## 377. Evening: automatic profile order, verdicts in the UI, first live rework round (2026-11-26)

`snapshot.agent-harness-8` (Project revision 9) pins two Developer and two Reviewer/Tester Agents: `agent.developer.work` and `agent.reviewer.work` on `codex-work` (priority 1) and `agent.developer` (revision 2) and `agent.reviewer.home` on `codex-home` (priority 2), so the runner uses `codex-work` first and switches to `codex-home` only when `codex-work` is not available at dispatch, as the owner asked; no switch has happened yet because `codex-work` stayed available. A full offline run on develop after Task 33 passed: 5105 passed, 29 skipped. Developer Tasks on `codex-work`, each reviewed by the live Reviewer/Tester and then by the lead: Reviewer/Tester verdicts shown in the Task detail UI with a 'Show verdict' button that loads the verified report (Task 34, checked in a browser against the live root), an owner walkthrough of one live Task with review in README (Task 35), a synthetic `/etc/passwd` and `/etc/group` in the command sandbox so checks can resolve the user (Task 36), a note that the Run stays open while the Task waits for approval (Task 37), and Lighthouse accessibility and console fixes (Task 38; merged by the lead after review because the Task itself closed FAILED, see below). Task 38's Reviewer step ended UNKNOWN twice ('a Developer tool action has an ambiguous outcome') although every recorded action had settled: the client cancels still-pending tool call handlers when a session closes, and the handler marked any cancelled call ambiguous, even one still queued behind the session's mediated request lock and even in a read-only session. Task 39 makes this precise: a call cancelled while waiting for the lock is not ambiguous, and read-only Reviewer/Tester sessions never mark ambiguity. Diagnostics now log each tool call's duration and any cancellation; reads waited up to 16 s behind a long check because mediated calls run one at a time. Task 36 produced the first live Reviewer REJECT and Developer rework round: the Reviewer rejected because the check sandbox still ran the owner's older code, the Developer left the change unchanged with a reasoned report, the workflow passed the unchanged result to the owner review, and the lead verified the change on the host (three username failures fixed; two remaining failures need systemd). Lead changes: `scripts/live/merge_result.py` merges the approved (rework-aware) result commit of a COMPLETED Task; the launcher help and README no longer forbid running the Product UI next to a live owner. At the time of this entry, the Product UI did not start a provider; the 2026-11-28 Runtime controls later added explicit START behavior with Fixed fake as the default and a separate confirmation for Codex live.

Rework records (format: [team design section 7](ENGINEERING_TEAM_AND_SDLC.md#7-failures-decisions-and-resumption)):

- Mediated tool call ambiguity. Expected: an Attempt is UNKNOWN only when an effect may have happened. Observed: a read-only Reviewer Attempt became UNKNOWN because queued, never-started tool calls were cancelled at session close. One change: Task 39 limits ambiguity to calls that entered the handler in writable sessions. Next comparable result: pending.


## 378. Product dashboard screen specifications (2026-11-26)

The [Product UI screen passes](ui-spec/README.md) now cover all twelve screens
of the owner-authored dashboard. The [implementation handoff](ui-spec/IMPLEMENTATION.md)
records the delivery order and open owner decisions. Coverage checks found all
158 scanned IDs in their extraction tables, including the approval IDs grouped
under the shell by the scanner. This checkpoint changes documentation only.


## 379. Product dashboard shell and Status Board (2026-11-26)

The Product shell and [Status Board](ui-spec/IMPLEMENTATION.md) now render the
existing bounded Task page, with honest state groups, search, paging, and the
original Task detail and queue actions. Frontend-only; the list still omits
Task goals. Checked both themes, narrow keyboard navigation, page states,
actual reads and exact queue retry through headless Chrome.


## 380. Product Task detail layout (2026-11-26)

Product Task details now surface current state and identity with keyboard
navigation to Overview, Results and review, and Task requests. The existing
API and exact request and retry semantics remain in place. Browser checks at
320px in both themes covered report selection, stale or late report refusal,
explicit decisions, queue receipts, and returning to the Board.


## 381. Product Connections layout (2026-11-26)

The Connections tab presents the existing Codex profile operations in a
responsive grid. It distinguishes stale and unknown quota evidence and places
disabled profile creation behind an accessible disclosure. Browser checks
used read-only Product profile data and intercepted writes for creation and
credit disable. Request and authorization rules remain unchanged.


## 382. Product Board landing page (2026-11-26)

The Board opens after Product discovery when the URL has no explicit page.
Existing bookmarks and browser history still select their requested page.
The fixture uses its existing Overview landing.


## 383. Recorded Product execution in Task details (2026-11-26)

Task detail now projects a bounded view of the already validated current Run
bundle and renders its recorded Steps and Attempts. Task lists, saved state,
and exact review reads are unchanged. Browser checks covered actual GETs,
quota/rework and UNKNOWN observations, isolated invalid progress, truncation,
late Project responses, keyboard navigation, and both themes.

## 384. Project-scoped Product Task links (2026-11-26)

Board and Task detail links now retain their Project across browser history.
An invalid scope cannot read records from the previously selected Project.
Saved request returns link directly to their original Project and Task.
A browser regression with overlapping Task IDs checks Back and Forward,
direct links, rejected scopes, and byte-identical cancellation retry.

## 385. Optional Product Task display title (2026-11-26)

New Product Tasks can retain an explicitly authored title for the Board and
detail. Untitled Task and submission serialization stays byte-identical.
Title conflicts follow exact request identity through owner reconciliation
and startup recovery. The Task list continues to omit private goals.

## 386. Local Codex profile retirement (2026-11-27)

`POST /api/v1/product/codex/profiles/{profile_id}/remove` retires and disables
the catalog profile before cleanup, preserving Agent and snapshot history
references. It removes only a safely identified local `auth.json`; incomplete
cleanup is retryable. It does not revoke the remote account/session, and Product
dispatch remains disabled for the retired profile. At the time of this entry,
the UI did not expose the action; see section 387 for the Connections control.
Standalone `codex-profile` observe/verify commands do not consult
catalog retirement, but cannot re-enable Product dispatch. A total of 129
focused profile/catalog/home/status tests passed outside the sandbox before one
additional HTTP regression was added; 16 profile-operations API tests passed
after that regression. Ruff, format, and mypy checks passed, as did the
independent credential/durable-format review. These are focused checks, not a
full-suite result. No live account or credential action was performed. Credit
use remains disabled; M2 remains open.

## 387. Connections local Codex profile removal control (2026-11-27)

The existing Connections UI exposes local profile removal through the status
`actions.remove` control. It requires confirmation that Product dispatch will
be permanently disabled, local `auth.json` will be removed when safe, and the
provider account/session will not be remotely revoked. Retired profiles are
shown as retired; REMOVED and INCOMPLETE outcomes have distinct feedback, with
incomplete cleanup retry guidance. Paid credit use remains unsupported and M2
remains open. Checks: `uv run --locked pytest -q tests/unit/test_ui_shell.py`
(70 passed), `node --check src/agent_harness/control_plane/web/app.js`,
`git diff --check`, and ASCII scan. No browser run or live account/credential
action was performed; the UI was not redesigned.

## 388. M2-A1 evidence record (2026-11-27)

The M2-A1 section of docs/M2_DELIVERY_PLAN.md holds the evidence record for baseline `8a6b07f5d1066763efacce861068eefa739ebc3b`. The candidate is not accepted. M2 remains open.

## 389. Authorized Codex Work turn on a disposable repo (2026-11-27)

One authorized `CodexAppServerAdapter.execute` ran against a disposable repo on profile `codex-work`, using the binary from product settings. Quota before the turn: five-hour 0 percent, weekly 35 percent, `ordinaryUsageAllowed` true, billing `SUBSCRIPTION_INCLUDED`, `allow_credit_use` false, `hasCredits` false. The turn succeeded with no tool effects. `instructionSources` was empty. The reply tokens were `AGENTS_NONE`, `SKILLS_NONE`, `HOOKS_NONE`, `MCP_NONE`, and `CREDS_NONE`. `config/read` showed the user layer and an empty system layer, with hooks, plugins, MCP, and bundled skills off, project instructions off, network off, and both `/tmp` excludes on. The child environment was the Harness allowlist; `CODEX_HOME` and `HOME` were the `codex-work` home. After process exit, Codex wrote `trust_level = trusted` for that disposable repo into the profile `config.toml`; the key was absent at `config/read`. The product owner was left at generation 34, `RECOVERY_REQUIRED`, process `ABSENT`. This does not verify isolation and does not accept M2. Still UNVERIFIED: this turn's `userAgent`, `skills/list`, command mediation, process-tree cancellation, live spend, the credit guard under `hasCredits`, automatic profile switch, remote session revocation, and M2 acceptance.

## 390. Observed CLI version kept on the invocation receipt (2026-11-27)

Commits `5703676` and `29b1329` retain the bounded `initialize.userAgent` version token on the existing invocation receipt, omitted when unset and without an invocation-store format change. Focused fake-server coverage passed; independent review approved serialization, digest, and privacy behavior. No provider process ran. M2 remains open.

## 391. A configWarning does not refuse the turn (2026-11-27)

The generated Codex schema defines `configWarning` as a warning payload (a required summary, plus optional guidance, path, and text range), not as a config-layer source. A documented healthy `--strict-config` launch does not emit it. A foreign layer is still refused by `config/read` through `validate_config_read_layers`. Commits `51f3745` and `5703676` add fake-server coverage showing that a buffered `configWarning` before `turn/start` does not refuse, and a generic `warning` still starts the turn; neither warning's text is stored. Offline checks only, no provider process, M2 remains open.

## 392. Generation 34 recovery read-only check (2026-11-28)

Read-only inspection of state root `/home/sr/.local/share/agent-harness/product` shows `runtime.main` at generation 34, basis `CODEX_PROCESS_BOUND_V1`, state `RECOVERY_REQUIRED`, process `ABSENT`, owner lock free, and `recovery_only` false. Recovering that generation records the absent process and does not spawn Codex. There is no separate recovery command. The next `product-runtime-start --live-codex` would open generation 35 and dispatch Codex because nine RUNNING Tasks have an open run and no step. That start was not run. M2 remains open.

## 393. Generation 34 resume stopped before recovery (2026-11-28)

Owner-authorized resume of `runtime.main`. A Harness scoped read-only quota observation of harness-owned `codex-work` (not an ambient Codex home) reported availability AVAILABLE, ordinary usage allowed, billing SUBSCRIPTION_INCLUDED, credits absent, five-hour window 1 percent of 300 minutes, weekly window 35 percent of 10080 minutes. Both catalog profiles had `allow_credit_use` false. `product-runtime-start --live-codex` for `command.live-start-35` targeted generation 34 and spawned a child. The child exited 2 with `ProductRuntimeStartupError`: abandoned generation remains recovery-fenced. The retained capsule matches except the runtime directory device id. Recovery returned GLOBAL_UNSAFE before writing the fence, so generation 35 was not opened and no Task was dispatched. No profile switch. No `product-runtime-stop` (no owner process, quota gate not reached). `command.live-start-35` stays PENDING; retry only that same request file. After the attempt the owner is still generation 34, RECOVERY_REQUIRED, process ABSENT, lock free, `recovery_only` false. Task states are unchanged: 10 RUNNING, of which 9 have an open run and no step. UNVERIFIED: generation 34 recovery, any later generation, dispatch of the resumed Tasks, automatic profile switch, and live task outcomes. M2 remains open.

## 394. Runtime directory device id is not a copied-state fence (2026-11-28)

`verify_capsule_physical_identities` in `recovery_capsule.py` treated the per-boot user tmpfs device id as a durable identity. Stored `/run/user/1000` device 109, current device 131, inode 1 on both sides; the ext4 state root and profiles root stayed device 66308. A reboot changes that tmpfs device id, and a boot-id mismatch only proves the owner process ABSENT. The profiles-root device check is unchanged. The same exception is ignored for the runtime directory in the manager-context directory recheck. One offline test accepts a runtime-directory device change and still rejects a profiles-root device change. The same `command.live-start-35` request was retried once with credits left off and no profile switch. The runtime-directory check passed and the recovery fence was recorded (`recovery_only` true). The child still exited before generation 35. The owner remains generation 34, RECOVERY_REQUIRED, process ABSENT, command PENDING. No commit. M2 remains open.

Follow-up: the runtime-directory device exception now requires valid, different stored and current boot IDs; same-boot and unknown-boot checks retain exact identity.

## 395. Reboot re-attests a replaced user-manager ControlGroup inode (2026-11-28)

A changed boot id re-attests the manager ControlGroup root when the cgroup device and configured path are unchanged; a same-boot inode change still returns `MANAGER_ROOT_IDENTITY_CHANGED`. A changed cgroup device, an unreadable directory, and a copied state root stay refusals. Offline tests only. No product-runtime-start and no commit. M2 remains open.

## 396. Generation 35 opened on the same live-start command (2026-11-28)

The uncommitted manager-root reboot re-attestation ran from this working tree. Before the retry, a Harness scoped read-only quota observation of harness-owned `codex-work` reported availability AVAILABLE, ordinary usage allowed, billing SUBSCRIPTION_INCLUDED, credits absent, five-hour window 1 percent of 300 minutes, weekly window 35 percent of 10080 minutes. Both catalog profiles still had `allow_credit_use` false. The same `command.live-start-35` request was retried once against generation 34, with credits left off and no profile switch. The child stayed up. Recovery cleared `recovery_only`, generation 35 opened, and the command succeeded with the owner RUNNING. No fence and no second start. Every new Attempt stayed on `codex-work`. Ten Tasks that were RUNNING moved to WAITING_FOR_APPROVAL. Successful readings during the run stayed under the gate: the five-hour window reached 66 percent and the weekly window 46 percent, then the idle reading was five-hour 0 percent of 300 minutes and weekly 48 percent of 10080 minutes, still AVAILABLE, ordinary usage allowed, and SUBSCRIPTION_INCLUDED. Neither window was observed at or above 90 percent, so `product-runtime-stop` was not issued. The owner remains generation 35, RUNNING. No commit. M2 remains open.

## 397. Product Task UI/API exact UNKNOWN Attempt reconciliation (2026-11-28)

Commit `0357040` adds an explicit stopped-owner reconciliation action to Product Task detail and `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/attempts/{attempt_id}/reconcile`. The UI and API require the exact displayed Run ID and a non-empty reason; the UI also requires confirmation. The core rechecks that Run under the owner lock before mutation because Attempt IDs can repeat across Runs. The operator request now also requires `run_id`. Existing clean STOPPED owner and process-use proof checks remain in force. The decision records FAILED with effects UNKNOWN and leaves the Task RECOVERING; it does not dispatch or resume execution. Focused API, reconciliation and UI-shell checks passed (201 tests); scoped Ruff, format, mypy, JavaScript syntax, ASCII and diff checks passed. UI verification was structural, with no interactive browser run. No provider or model turn was used. This does not establish live isolation, complete recovery, or M2 acceptance.

## 398. Headless browser check of UNKNOWN Attempt reconciliation (2026-11-28)

A local Chromium run against a disposable mock Product API verified blank-reason refusal and focus, declined-confirmation no-write behavior, the exact Run ID and reason on the confirmed POST, and a refreshed RECOVERING Task with effects UNKNOWN. No Product state or provider was touched. This focused workflow does not accept M2-U3 or M2.

## 399. Installed-wheel owner readiness after wait timeout (2026-11-28)

The source-external Python 3.13.12 installed-wheel private process-bound fake-owner selector exceeded the controller's five-second wait while the child verified executable identities in its recovery capsule. The same START command resolved RUNNING after about eight seconds; STOP then succeeded and released the lock. Commit `cdb1b4c` updates the selector to retry the exact command within its durable deadline, assert that retry does not spawn a duplicate, and clean up its private child on failure. The focused selector passed (1 passed in 13.07 seconds); Ruff, format, mypy, and diff checks passed. This is offline fake-owner evidence only, not real systemd/cgroup process-tree containment, live-provider behavior, or M2 acceptance.

## 400. Codex capability evidence reflects current live use (2026-11-28)

Commit `3196834` removes the stale capability claim that the real Codex binary had never run. The capability evidence and Codex adapter/runner docs now cite the authorized live Product Tasks, direct adapter turn, and recovery observations, while keeping isolation, billing enforcement, and process containment unverified. The live-admission matrix also distinguishes current-path use from unverified `initialize.userAgent`, full isolation, paid-use, and cancellation evidence. The focused capability test passed (1 passed); Ruff, format, mypy, ASCII, and diff checks passed. No live action was performed. M2 remains open.

## 401. Installed-wheel offline profile switch after fake quota (2026-11-28)

Commit `1137562` seeds test-only eligible credentials for both disposable profiles in the installed-wheel selector, so it reaches the quota and profile-selection behavior. The distinct-account case continued from the retained checkpoint on the secondary fake profile and passed in 55.99 seconds with a 90-second Task deadline; the shared-account case passed by remaining WAITING_FOR_QUOTA in the paired run. Ruff, format, mypy, and diff checks passed. This is offline fake AppServer evidence only; live switching, complete recovery, and M2 acceptance remain open.

## 402. Installed-wheel owner rechecks a disabled profile after quota wait (2026-11-28)

Commit `e62e656` extends the installed-wheel due-wait selector. It disables the only Codex profile while the Task is parked in WAITING_FOR_QUOTA, then makes the wait due. The owner refreshes the wait without adding a process-use record or Attempt, and STOP drains successfully. Existing same-generation and owner-restart resume cases remain covered. The source-external selector passed 3 cases in 124.15 seconds; Ruff, format, mypy, and diff checks passed. This is offline fake AppServer evidence only; live restriction rechecks, complete R1 recovery, and M2 acceptance remain open.

## 403. Installed-wheel owner rechecks a revoked Role after quota wait (2026-11-28)

Commit `7738714` extends the installed-wheel due-wait selector with Role revocation while the Task is parked in WAITING_FOR_QUOTA. When the wait becomes due, the owner refreshes the wait without a new Attempt or process-use record, then drains STOP. The profile-disabled case, same-generation resume, and owner-restart resume remain covered. The source-external selector passed 4 cases in 138.70 seconds; Ruff, format, mypy, and diff checks passed. This is offline fake AppServer evidence only; live restriction rechecks, complete R1 recovery, and M2 acceptance remain open.

## 404. Installed-wheel owner rechecks profile drift after quota wait (2026-11-28)

Commit `d1ee3e2` extends the installed-wheel due-wait selector with a catalog profile revision change that differs from the Task's pinned snapshot. When the wait becomes due, the owner refreshes the wait without adding a quota process-use record or Attempt, then drains STOP. The disabled-profile, revoked-Role, same-generation resume, and owner-restart cases remain covered. The source-external selector passed 5 cases in 160.63 seconds; Ruff, format, mypy, and diff checks passed. This is offline fake AppServer evidence only; other profile changes, live restriction rechecks, complete R1 recovery, and M2 acceptance remain open.

## 405. Installed-wheel owner retries a lost quota wait index (2026-11-28)

Commit `0af4726` extends the installed-wheel due-wait selector by deleting the Task's quota-wait index while it remains WAITING_FOR_QUOTA. The owner treats the missing index as due, performs a fresh available-quota observation, and dispatches one Attempt. The same selector also passes same-generation, owner-restart, disabled-profile, revoked-Role and pinned-profile-drift cases. The source-external selector passed 6 cases in 204.34 seconds; Ruff, format, mypy, and diff checks passed. This is offline fake AppServer evidence only; live continuation, stale/error observation cases, complete R1 recovery, and M2 acceptance remain open.

## 406. Installed-wheel owner backs off after a quota observation error (2026-11-28)

Commit `a9f627b` adds a fake AppServer quota-read error during a due owner visit. The owner records one quota-observation process-use and a durable future retry, leaves the Task WAITING_FOR_QUOTA without a Step, Attempt or invocation, and does not rediscover it before the retry is due. The focused source-external installed-wheel case passed (1 passed in 33.11 seconds); Ruff, format, mypy, and diff checks passed. This is offline fake evidence for one error signal; other stale/unknown variants, live behavior, complete R1 recovery, and M2 acceptance remain open.

## 407. Installed-wheel owner requires fresh availability after UNKNOWN and reset hints (2026-11-28)

Commit `78f1e74` adds two owner scenarios. An UNKNOWN quota response after a due visit records a durable future retry without creating a Step, Attempt or invocation. A future reset hint on a due wait does not defer the visit: the owner makes a fresh quota observation, records the still-exhausted result, and replaces the stale hint with a new wait. Both scenarios pass through the installed wheel and process-use boundary. The source-external selector ran the existing observation-error case and both new cases (3 passed in 95.75 seconds); Ruff, format, mypy, and diff checks passed. The stale-data case is the future reset hint; the quota contract sets no age threshold for observed_at. This is offline fake evidence only; other stale/error variants, live behavior, complete R1 recovery, and M2 acceptance remain open.

## 408. Installed-wheel owner cancels a due quota-wait Task (2026-11-28)

Commit `022cc3f` adds an installed-wheel fake-owner scenario that queues the exact cancellation request while the Task lock is held and its quota wait is made due. The owner closes the Task and Run as CANCELLED, creates no Step, Attempt or invocation, removes the wait, leaves the process-use journal unchanged, and drains STOP cleanly. The source-external selector passed (1 passed, 57 deselected); scoped Ruff, format, mypy and diff checks passed. This is offline fake evidence only; live cancellation behavior, the remaining R1 recovery cases, and M2 acceptance remain open.

## 409. Host-gated installed-wheel fake owner cancels active turn through real systemd scopes (2026-11-28)

Commit `aca6f91` extends the host-gated installed-wheel `CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1` fake-owner case with active-turn cancellation while retaining normal completion. The test uses the local fixed fake AppServer and a non-secret eligibility marker in disposable test state. On this host, both variants ran through actual user-systemd scopes (2 passed, 57 deselected; no skips). Cancellation after fake `turn/start` sends `turn/interrupt`, settles Task/Run/Step/Attempt as CANCELLED, retains the invocation receipt with `process_terminated=true`, confirms the Task unit is gone, and leaves no `codex-*` units after STOP. Scoped Ruff, format, mypy and diff checks passed. This is offline fake-provider/systemd evidence only; it does not establish real Codex behavior, complete P3 recovery, or M2 acceptance.

## 410. Product submission context preview (2026-11-30)

The read-only Product preview resolves the exact current Project revision and server-selected snapshot, then shows instruction layers in ProductRunner order and per-Agent snapshot candidates. It omits account profile data, checks no live Agent eligibility, and does not repin existing Tasks. Two focused API tests, a direct HTTP route probe, UI focus-source checks, JavaScript syntax, Ruff and scoped mypy passed. Browser interaction was not verified; M2-U3 remains open.

## 411. Active Product exact-unit STOP race recovery (2026-11-30)

Commit `1dbfa8c` classifies a fresh matching ABSENT or terminal unit before stop dispatch as `NO_STOP`, without a signal. After one dispatched exact stop whose joined helper reports an uncertain outcome, the owner can continue only after matching terminal/ABSENT reobservation, retained child exit and the existing two-observation complete subtree proof. Changed identity remains fenced, and caller cancellation during helper drain remains cancellation. The standalone active-to-terminal path also pins InvocationID and ControlGroup when no retained OBSERVED record is supplied. Seven focused offline cases passed; scoped Ruff, format, mypy and `git diff --check` passed. No host systemd or provider action ran. This does not establish durable `PROVEN_EMPTY`, complete P3 acceptance or M2 acceptance.

## 412. Correct Product overview Runtime control availability copy (2026-11-30)

Commit `96454f3` corrects two Product overview messages that said Runtime Start/Stop controls were unavailable. The messages now direct users to Runtime in the sidebar and explain journal/owner-state gating and possible command refusal. No behavior changed. `node --check` and diff checks passed. No Runtime or provider action ran; M2 remains open.

## 413. Host-gated installed-wheel fake owner times out an active turn (2026-11-30)

Commit `21f2430` updates the host-gated installed-wheel fake-owner timeout case to retry the same pending START within its durable deadline when one five-second controller observation expires; the test asserts the retry does not spawn a duplicate. The focused test passed (1 passed in 32.64 seconds). It verifies the fake AppServer attempt's 15-second TIMEOUT, process termination, task-scope disappearance, and clean STOP/restart through the real user systemd manager. This is offline fake-provider evidence; live Codex process containment and complete P3 recovery remain open. No live provider action ran; M2 remains open.

## 414. M2 live tests authorized within ordinary quota (2026-11-30)

The user clarified that live tests needed to complete M2 are authorized within ordinary subscription quota and current Product limits. This includes the non-turn checks and model turns required by named M2 criteria, one live Task at a time with existing approved PRODUCT Roles and profiles. Paid use, purchased credits, top-up, and paid fallback are prohibited; quota exhaustion must not be forced. This supersedes the 2026-11-28 verify-only action limit. The authorization does not bypass product safety gates or the Runtime UI confirmation. No provider action was performed as part of this documentation update. Current conditions and stop rules are recorded in [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md#current-boundary).

## 415. M2 non-turn live profile check while owner needs recovery (2026-11-30)

The owner-authorized non-turn `codex-profile verify codex-work` returned SUCCESS, ELIGIBLE, `AUTH_VERIFIED`, Codex `0.172.0`, and `SUBSCRIPTION_INCLUDED` billing. At 11:02 UTC its CHECK_LOGIN quota observation was FRESH and AVAILABLE, with 4% of the five-hour 300-minute window and 84% of the weekly 10080-minute window used. The catalog profile is enabled and `allow_credit_use=false`. No Task dispatch or model turn occurred; this is a timestamped observation, not M2 acceptance. At 11:07 UTC, Product Runtime inspection showed generation 35 RUNNING with its process ABSENT, `recovery_only=false`, and lock AVAILABLE. No START or STOP was issued because its recovery and Task-queue effects remain unaudited; the read-only Task inventory did not complete. M2 remains open.

## 416. Drupal first working project (2026-12-01)

Prioritize reducing owner review time on a real Drupal PR. The first standalone check replays
the DCCOURTS-196 deployment split from local Git history. Next, run the project's PHPCS, PHPStan
and Psalm checks against the candidate and distinguish local results from the remote Sonar gate.
Use the existing subscription, Luna/Terra for ordinary work and Sol rarely. Astra is owner-only.
The existing manual CLI homes are workflow references. Product profiles remain separately provisioned.

## 417. Local Drupal PHP checks on DCCOURTS-196 (2026-12-01)

The standalone PHP check command runs the candidate archive against the prepared DCCOURTS
Composer installation and records each analyzer's exit status in its output. On `3e21f3253`
PHPCS and PHPStan passed and Psalm reported UndefinedInterfaceMethod in CourthouseInfoController.
On `ae7936f49` all three passed under the project's warning policy. Sonar status and automatic
Product Task integration are still open. See the [Drupal workflow](../README.md#first-working-project-drupal).

## 418. Combined local Drupal delivery check (2026-12-01)

The local delivery entry point pins target and candidate commits once and runs both
the REST rollout review and DCCOURTS PHP checks. Sonar remains a separate remote
result; Product Task integration remains open.

## 419. Committed deletion reads for Drupal checks (2026-12-01)

The workspace manager can read selected deleted blobs between full commit IDs through its
existing bounded Git boundary. This is a building block for Product rollout checks, not a
validation result or an enabled Product workflow.

## 420. Committed Drupal REST removal review (2026-12-01)

The Drupal rollout checker interprets deleted committed plugin and resource configuration
files using the Task workspace boundary, returning the Task, target, candidate, merge base and
matched deletions. It does not inspect active site configuration, run PHP checks or publish
Product Task results. Product integration remains open.

## 421. Proposed Codex local configuration mask (2026-12-01)

The [design proposal](CODEX_LOCAL_CONFIG_MASK_DESIGN.md) identifies a versioned
wrapper and recovery boundary for masking local system config before provider
startup. It is not implemented and does not establish full isolation.

## 422. Explicit Product Drupal REST rollout check (2026-12-01)

The Product API runs the committed REST removal check for an exact published review target
and an explicitly supplied PR target commit. It rechecks Task and report identity before
returning. Results are not persisted and do not include active site, PHP or Sonar checks.

## 423. Codex cloud configuration source research (2026-12-01)

[Source research](research/CODEX_CLOUD_CONFIG_BOUNDARY.md) records the startup,
cache, shared-network and pre-start plan limits for pinned Codex 0.172.0. It
establishes no live isolation or M2 acceptance.
## 424. Product review Drupal REST check control (2026-12-01)

The Product review screen offers an explicit committed REST removal check for the loaded report
and a user-supplied destination commit. Results are transient; active site, PHP and Sonar checks
remain separate.
