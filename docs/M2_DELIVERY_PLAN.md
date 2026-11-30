# Remaining M2 delivery plan

Current status (2026-11-30): M2 remains open. MASTER_PLAN sections 371-387 record the earlier live Developer and Reviewer/Tester Tasks, recovery and Product UI workflows. Sections 388-409 record the M2-A1 inventory, later live observations, offline reconciliation UI/API integration and browser verification, installed-wheel fake-owner readiness and offline profile-switch, restriction-recheck, lost-wait-index, error-backoff, UNKNOWN-response, reset-hint and due-wait cancellation checks, one active-turn cancellation through actual user-systemd scopes with the fake AppServer, and corrected current capability evidence; none establishes complete live isolation or accepts M2. Sections 410-413 add the Product submission context preview, offline exact-stop race recovery, corrected Product overview Runtime control copy, and host-gated installed-wheel fake-owner timeout evidence. Section 414 records the current live-test authorization, and section 415 records a fresh non-turn profile verification; neither closes M2. The timeout case retries the same pending START after its five-second observation expires, then verifies the fake AppServer TIMEOUT, process termination, scope disappearance, and STOP/restart through user systemd. New offline work adds reboot-aware process-bound recovery, exact Run and Attempt IDs for stopped-owner UNKNOWN reconciliation through the operator and Product Task UI/API, Product Runtime START/STOP controls, the observed Codex CLI version on invocation receipts, non-fatal warning notification coverage, and pinned device-auth source research. The pinned AppServer login flow is not safe to enable through the current packaged launch path until config-source containment is established through startup and post-auth reload. The reconciliation decision keeps effects UNKNOWN and the Task RECOVERING; its existing stopped-owner and process-use checks remain required. The owner deferred further UI redesign on 2026-11-27 while prioritizing M2 functionality; existing UI remains usable. Connections exposes confirmed local removal and distinct REMOVED/INCOMPLETE feedback, with retry guidance for incomplete cleanup. The offline subscription-only in-turn guard is accepted (MASTER_PLAN section 127); paid-credit opt-in/enforcement is not implemented, live billing assurance is unverified, and remote account/session revocation remains unsupported. Credit use remains disabled.

Owner authorization update (2026-11-30): M2-scope live tests are authorized within ordinary
subscription quota and current Product limits. Paid use, purchased credits, top-up, and paid fallback
are prohibited. See [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md#current-boundary).

Planning baseline: `develop` at `21f2430`, refreshed through MASTER_PLAN section 414. This is the
current execution map for [MASTER_PLAN section 7](MASTER_PLAN.md#7-m2---one-real-provider-and-the-basic-release-candidate),
not new product requirements or implementation evidence. The specification and accepted protocols
govern behavior; MASTER_PLAN sections 12 onward preserve dated delivery evidence. Refresh this map
when a slice lands. No percentage or historical handoff authorizes milestone completion.

## Accepted foundation and remaining boundary

| Area | Reusable evidence | Still required |
| --- | --- | --- |
| M1 | [Accepted fixture milestone](M1_ACCEPTANCE.md) | No repeat of M1; its acceptance grants no product-provider authority |
| Codex and Developer | [Composition](CODEX_RUNNER.md), [mediated controls](DEVELOPER_CONTROL_HANDOFF.md), [provider settings](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md), MASTER_PLAN 127, 347, 350-351, 353, 355-356, 358, 360, 363, 371-377 | The pinned live composition and live Developer/Reviewer Tasks are recorded in sections 363 and 371-377; the Developer and Reviewer/Tester Roles are active in the local Product catalog. Offline policy and ledger checks do not establish complete live isolation. Preserve live isolation, billing and full milestone acceptance as open. Credit use remains disabled. |
| Task execution | [Product runner](PRODUCT_RUNNER.md), MASTER_PLAN 107-130, 371-377, 401-409 | Live Developer and Reviewer/Tester Tasks, review/rework, and post-reboot recovery have been recorded. Offline installed-wheel fake AppServer selectors cover distinct-account switching from a retained checkpoint, shared-bucket refusal, profile and Role restriction rechecks, pinned-profile drift, fresh availability after a lost wait index, durable backoff after one observation error or UNKNOWN response, fresh availability checks despite a future reset hint, and due-wait cancellation without new Attempt or invocation. A host-gated installed-wheel fake-owner case also cancels an active turn through actual user-systemd scopes; live profile switching and real-provider cancellation have not been observed. Complete recovery and M2 acceptance remain open |
| Product owner | MASTER_PLAN 123-128, 151-155, 160-161, 222, 265, 312-314, 371-377 | Ordinary startup remains `FIXED_FAKE_V1`; an explicit live Codex path has run owner-authorized Tasks. The 2026-11-26 reboot recovery is recorded in section 372, but does not close complete recovery or establish live isolation. Fake-owner and process-use evidence remains bounded by its stated scope |
| Product Task API | [Accepted T1 behavior](M2_PRODUCT_TASK_API_PROPOSAL.md), [submission queue](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), [Task-resume store](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md), [cancellation store](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md), MASTER_PLAN 236-265, 307-309, 315 | Standalone submission, resume, and cancellation stores and one-record submission reconciliation are independently accepted; tracked submission delivery with pristine partial-submission recovery is implemented offline. The current ten fixed Product Runtime resources are pinned under digest v4. Queue-only submission POST, bounded Task list GET, read-only Task detail GET, verified artifact-byte GET, Task resume POST, Task cancellation POST, and exact-result Task review POST are implemented. Resume delivery uses the recovery-first ProductRunner facade. Project cursors traverse bounded pages across terminal rows, incomplete scans block scheduler discovery, and STOP drains settled delivery results; prior `ADMITTED` claims still require `NO_DISPATCH` before a new delivery claim. Cancellation owner delivery interrupts and drains scheduler/resume visits, projects outcomes from retained journals, completes Project sweeps fairly, and waits through STOPPED/STOPPING until the next START. Independent implementation review approved the cancellation delivery slice. Four test-only sequences now cover submission-to-owner response-loss/reconciliation, fake-backed report-to-review replay, real ProductRunner/SQLite closure with moved-head refusal, and installed fixed-fake owner execution through report and exact review closure. Full T1 acceptance remains open |
| Process identity and recovery | MASTER_PLAN 132-161; standalone journaled launcher/coordinator, recovery gate and typed Task/Attempt binding are implemented offline | Live Product Codex owner use and one post-reboot recovery are recorded in MASTER_PLAN sections 371-372; complete recovery acceptance remains open |
| Process-bound owner basis | MASTER_PLAN 158, 160-161 | `CODEX_PROCESS_BOUND_V1` has a durable contract and existing-owner recovery/Task binding; startup remains `FIXED_FAKE_V1`. Resource validation now selects enabled Agents by the exact launch basis, and reopened resources use the persisted owner basis ([section 345](MASTER_PLAN.md#345-m2-process-bound-resource-binding-by-runtime-basis-2026-11-24)). The ownerless queue API validates supported fake or Codex catalog Agents without selecting an execution basis ([section 346](MASTER_PLAN.md#346-m2-pre-owner-product-api-queue-composition-2026-11-24)). An explicit owner-selected live composition accepting only the owner-configured Codex binary was first implemented offline ([section 326](MASTER_PLAN.md#326-m2-live-codex-composition-for-codex_process_bound_v1-2026-11-24)) and later exercised in owner-authorized runs (sections 371-377), without establishing complete live isolation |
| Product configuration staging | MASTER_PLAN 344, 348-349, 352, 354, 357, 359; [operator staging steps](LOCAL_OPERATOR.md#staging-a-project-and-repository), [inactive Profile staging](LOCAL_OPERATOR.md#staging-an-inactive-profile), [manifest authoring](LOCAL_OPERATOR.md#authoring-the-product-runtime-manifest), [snapshot building](LOCAL_OPERATOR.md#building-a-product-snapshot), [preparation status](LOCAL_OPERATOR.md#inspecting-product-preparation-status) | An owner can provision an absent infrastructure root, save a roleless Project revision, CAS-save/read repository settings, stage/read a disabled no-credit/no-credential Profile, create/read a manifest for an existing enabled Project binding to an already-approved PRODUCT Role, and build/read a snapshot from explicit existing Agent IDs. Snapshot build requires approved PRODUCT Roles and already-enabled Profiles, may update the Project's selected Role/Agent set, records catalog provenance, and pins an optional Developer policy only with an explicitly supplied expected digest matching exact safe settings for that Project/snapshot. Without the expected digest, settings policies are not pinned. Settings observation and snapshot writes are not atomic; current runtime grant checks refuse absent or changed digests, while pinned Product live composition wires the gate (MASTER_PLAN section 363). `product-preparation-status` still does not inspect snapshots or auth state; startup readiness remains `NOT_ASSESSED`. No Role approval, Profile enablement, credential, grant, or provider action is authored, and the root is not asserted start-ready |
| UI | [M1 UI integration](UI_INTEGRATION.md), [design brief](UI_DESIGN_BRIEF.md), MASTER_PLAN 378-385 and current Runtime update | Product UI reads Projects, Tasks, recorded execution, review data and Codex profile status; Board and Task views are recorded in sections 378-385, and Runtime START/STOP are described in the current update. Runtime selection offers Fixed fake by default and a separately confirmed live Codex mode. Further UI redesign was deferred by the owner on 2026-11-27 while M2 functionality is prioritized; existing UI checks do not establish live isolation or M2 acceptance |

## Execution rules

- All cards below are planned remaining work at the baseline, not dispatched assignments. Before
  choosing a card, inspect current `develop`, active worktrees and newer delivery records; reuse any
  accepted delta rather than duplicate the colleague's work.
- The lead prepares one junior-owned implementation brief at a time with the card ID, baseline,
  exact allowed files, worktree/Git owner, dependencies, observable result, failure cases and check
  commands. Paths below are ownership boundaries, not authority to change every file in a directory.
  Split a card at a contract/review boundary when its implementation would otherwise mix outcomes.
- Junior implements and repairs within scope. Follow [the delegation policy](../AGENTS.md#small-verifiable-changes)
  for demonstrated obstacles and independent review. Security, persistence, concurrency, shared
  interfaces and recovery require review before dependent implementation expands.
- Default tests use fake providers and disposable state. Explicit OS integration and authorized
  live evidence have separate commands and reports; neither is an implicit ordinary refresh.
- Pin supported CLI/tool identities from current code. A CLI upgrade requires fresh compatibility
  evidence; updating the developer's CLI does not update product support.
- Do not import ambient homes/configuration/credentials, replay unknown effects, copy native
  session files, infer quota from reset time, or add paid fallback. Paid opt-in and Role activation
  remain governed by their existing approval/enforcement boundaries.

## Ordered work cards

### M2-P1. Bind Runtime recovery to exact process-use evidence

Status: accepted offline after independent implementation review.
Depends on: accepted MASTER_PLAN 157-160. The existing-owner profile process-use gate is accepted
in section 160; section 161 records typed Task/Attempt binding and Product Task recovery integration.
Boundary: `core/product_runner_types.py`, runner recovery call sites, `runtime/product_recovery.py`,
and `providers/codex/process_use_recovery.py`; storage changes only if the accepted port requires them.
Result: the retained Runtime/generation, capsule, profile, process-use and Attempt identities select
the exact recovery authority. Both Task scopes and quota scopes are covered. The caller holds the
owner recovery fence; the coordinator cannot fabricate it. Product's existing-owner process-use
gate runs before Project scans, and Product injects a typed request/proof resolver into both crash
recovery and explicit Attempt reconciliation. Fixed-fake startup and the legacy profile-only port
remain compatible.
Accept: wrong basis/digest/generation/Attempt, missing intent, unknown unit, late launcher, lock
contention and partially appended proofs stay fenced; terminal proof reuse still performs fresh
observations. No profile-only legacy cleanup, forward dispatch or Task mutation before full proof.
Checks: `test_product_runtime_recovery.py` (25 passed), `test_product_runner_recovery.py` (86 passed),
and `test_codex_process_use_recovery.py` (13 passed), 124 focused tests total; scoped Ruff/format,
full mypy (256 files), and `git diff --check` passed. The independent Sol review approved with no
blocking findings. Focused evidence includes exact request echo and request ID, current-pass
membership, duplicate full-key refusal across profiles, missing/wrong-key/wrong-generation/quota/
corrupt/nonterminal history refusal, owner-fence revalidation, no legacy fallback or writes,
fixed-fake compatibility, and unknown-action preservation. The full repository suite was not run.
This acceptance is offline: startup remains `FIXED_FAKE_V1`; fixed-child Codex launch wiring and
end-to-end restart acceptance remain open.

### M2-P2. Compose one pinned provider boundary through the fixed child

Status: P2 composition design, P2a, P2b gate contract/standalone primitive, and P2b-2 contracts
and implementation slices through 2p plus the Task-side 2q adapter are accepted offline after
independent review. The latest 2n owner-operation coordinator, 2o active cleanup guard/exact stop,
and 2p exact-scope proof/terminal resolution are independently accepted by Sol. Project/profile
pin selection, owner-mediated quota observation, and the private generation test-composition seam
are also accepted; 2u adds one offline ProductRunner Task-to-coordinator route probe using an
instrumented adapter, and 2v exercises the generation-derived Codex adapter against the repository
fake AppServer through the owner coordinator, ending unresolved. The private code-owned composition
now spans parent START registration, fixed child bootstrap, pre-recovery/pre-claim validation,
generation launch, active cleanup and abandoned recovery. Installed-wheel evidence covers one
active Task STOP/drain, one interrupted-owner recovery and unknown profile-inventory refusal followed
by retry. This remains partial offline evidence: the full P2/P3 failure matrix is open, and ordinary
Product startup stays `FIXED_FAKE_V1` until separate live-admission gates allow any production Codex
selection. See [MASTER_PLAN sections 219 and 222-223](MASTER_PLAN.md#219-m2-p2b-active-task-boundary-recovery-wired-offline-2026-11-09).
See [MASTER_PLAN section 184](MASTER_PLAN.md#184-m2-p2b-2o-active-cleanup-guard-and-exact-stop-implemented-and-accepted-offline-2026-11-08),
[section 185](MASTER_PLAN.md#185-m2-p2b-2p-exact-scope-empty-proof-and-terminal-resolution-accepted-offline-2026-11-08),
[section 213](MASTER_PLAN.md#213-m2-p2b-2w-private-process-bound-owner-composition-accepted-offline-2026-11-09),
the [accepted P2b-2 mediation contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
and [MASTER_PLAN section 165](MASTER_PLAN.md#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07).

The accepted design requires parent-owned durable START selection, but did not define how the child
obtains private fake manager-capture and process-use-supervisor injections across the subprocess
boundary. The offline transport amendment was independently accepted on 2026-11-09 and implemented
for the private fake-only test composition, including complete fake OS-port injection. The normal
command service and CLI remain fixed-fake; the test composition does not close P2, P3 or live
admission. See [MASTER_PLAN sections 220-223](MASTER_PLAN.md#220-m2-p2-offline-child-composition-transport-contract-accepted-2026-11-09).

Depends on: P1 accepted and the accepted [fixed-child composition design](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2-fixed-child-composition-and-selection-design).
Boundary: `runtime/product_resources.py`, `product_startup.py`,
`product_generation.py`, `product_owner_process.py`, and Codex runner/launcher/quota composition.
Result: every Project runner and the child use the same immutable configuration, capsule and typed
boundary. Task and quota launches retain intent before spawn and exact observation after join.
Select `CODEX_PROCESS_BOUND_V1` only for the verified composition with its retained V2 capsule;
ordinary defaults stay fake-only until the separate live admission gates pass.
Accept: provider settings changed before claim or during handoff fence/drain the generation;
orphan capsules, duplicate process IDs and missing observations grant no launch/recovery authority.
Fake-server composition cannot enable live model calls or activate a Role.
Checks: focused resource/startup/owner and launcher integration, non-Product byte pins, review.

#### M2-P2a. Pin Product START execution basis across parent and child

Status: accepted offline after independent Sol review on 2026-11-07. Source commits: `d2c10b0`
and `291fef8`, merged to `develop`.
Objective: persist the fixed-fake execution basis in Product START and verify the same selection
across the parent launch binding, fixed child, and ClaimStart before any owner claim.
Depends on: accepted M2-P1 and the independently accepted M2-P2 composition design above.
Boundary: `contracts/runtime.py`, `state/runtime_control.py`, `state/sqlite_runtime_control.py`,
`runtime/product_control.py`, `runtime/product_launch_binding.py`,
`runtime/product_process_controller.py`, `runtime/product_owner_process.py`,
`runtime/product_startup.py`, their focused control/startup tests, README status, and this plan.
Result: ordinary Product START durably records `FIXED_FAKE_V1`; the parent binds the basis from the
exact pending command, and the child refuses absent or mismatched selection/resource/provider pins
before ClaimStart. Public Product control does not select Codex. Codex composition/dispatch remain
unavailable until a later P2 slice.
Accept: STOP cannot carry a START basis; claim basis equals the pending command and child binding;
missing or mismatched bases/digests write no claim; EMPTY_OWNER_ONLY and FIXTURE_DISPATCH serialized
bytes remain exact; fixed-fake startup compatibility remains intact.
Checks: 232 passed with `uv run --locked pytest -q tests/unit/test_sqlite_runtime_control.py
tests/unit/test_runtime_control_history.py tests/unit/test_product_runtime_command_service.py
tests/unit/test_product_runtime_resource_factory.py`. Scoped Ruff check and format check passed;
`uv run --locked mypy src tests` passed with 256 source files. `git diff --check` and the authored
file ASCII scan passed. Two additional tests for absent and mismatched durable START basis refusal
also passed. Independent Sol review approved the implementation with no blocking findings. No Codex
adapter/quota modules or live/systemd/provider/account/model/paid actions.

#### M2-P2b. Define the active-generation Task/quota process-use gate

Status: gate contract, standalone P2b-1 primitive, P2b-2 owner-task mediation contract, and
P2b-2 protocol-task ownership clarification accepted offline after independent Sol review on
2026-11-07. The P2b-2a external client session, P2b-2b standalone exact `OBSERVED` readback,
P2b-2c acquisition-backed profile-lock duplication, P2b-2d typed owner request boundary, and
P2b-2e owner profile-lock capability bridge are also implemented and accepted offline.
The active owner-operation cleanup path now proves exact scope emptiness and gates terminal
resolution through 2p. Task-side owner-mediated Codex adapter support is implemented and accepted
offline in 2q; exact Project/profile pin selection is accepted offline in 2r and owner-mediated
quota observation is accepted offline in 2s. Product Runtime generation wiring, process-bound START,
and installed STOP/recovery lifecycle integration remain open; current Product startup is still
fixed-fake only. See the
[accepted active-generation gate contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-active-generation-process-use-gate),
[accepted P2b-2 mediation contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation),
and [protocol-task ownership clarification](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-p2b-2-protocol-task-ownership-clarification).
Implementation evidence is in [MASTER_PLAN section 165](MASTER_PLAN.md#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07),
[section 167](MASTER_PLAN.md#167-m2-p2b-2-protocol-task-ownership-clarification-accepted-offline-2026-11-07),
and [section 168](MASTER_PLAN.md#168-m2-p2b-2b-exact-observed-append-and-readback-implemented-and-accepted-offline-2026-11-07)
and [section 169](MASTER_PLAN.md#169-m2-p2b-2c-acquisition-backed-profilelock-duplication-implemented-and-accepted-offline-2026-11-07).
The offline cleanup implementation is recorded in [MASTER_PLAN section 184](MASTER_PLAN.md#184-m2-p2b-2o-active-cleanup-guard-and-exact-stop-implemented-and-accepted-offline-2026-11-08)
and [section 185](MASTER_PLAN.md#185-m2-p2b-2p-exact-scope-empty-proof-and-terminal-resolution-accepted-offline-2026-11-08).
Prerequisites: accepted M2-P1, accepted M2-P2 design, and accepted P2a. The reviewed contract is
the required basis for a separate runner implementation brief.
Objective: specify active `RUNNING` owner authority, bounded admission through launcher join and
`OBSERVED` readback, and a separate exclusive generation lease for full Task/quota process-use
lifetimes and recovery.
Boundary: generation authority, ProjectRunner Task and quota entry points, GenerationDispatchHandoff,
Codex process-use launch/recovery, exact journal membership, and proof consumption. Contract only;
no source behavior is claimed.
Future implementation acceptance race tests (not run):
`test_process_use_admission_linearizes_intent_and_spawn_against_stop`,
`test_stop_commit_failure_keeps_admission_closed`,
`test_scope_inherited_profile_lock_is_released_before_recovery_lock`,
`test_clean_stop_drain_does_not_require_recovery_fence`, and
`test_undrained_stop_requires_exact_owner_recovery_before_cleanup`. Proof/STOP arbitration tests:
`test_consumed_attempt_proof_finishes_while_stop_waits_for_lease` and
`test_stop_before_proof_consumption_aborts_without_task_writes`. They must also prove exact
current-generation journal pages, full Task invocation keys, quota IDs that cannot satisfy Task
proof, exact-unit stopping, lock order/no deadlock, and fresh proof consumption. Busy locks,
ambiguous writes, unknown units/observations, changed pins, unresolved spawn admission, and stale
proofs produce no Task mutation or new launch. Use disposable fake app-server/profile fixtures
only. Preserve P2a; Codex startup selection and M2-S1/M2-S2/live authority remain closed. The
accepted contracts do not imply Product/Codex implementation; future race tests have not been run.

##### M2-P2b-1. Implement standalone generation process-use gate

Status: accepted offline after independent Sol review on 2026-11-07. Source commits: `72a8239` and
`638029d`. This is the first bounded code slice under the accepted P2b contract, not acceptance of
the full gate or P2 composition.
Scope: add a standalone async primitive with one exclusive lifetime lease for simulated Task and
quota uses, a separate short admission section, and monotonic STOP admission closure that does not
wait for a held lifetime lease. Bind all operations to one exact generation; reject new or queued
leases and post-close admissions. Guarantee lock release on normal exit, exceptions, and
cancellation. Leases are task-affine; reject foreign-task lease operations, recursive admission,
and close from within an admission section. Keep ProductGeneration, runners, Codex launch/recovery,
quota wiring, provider startup, systemd, and fixed-fake startup unchanged.
Result: `src/agent_harness/runtime/product_process_use_gate.py` and its focused asyncio tests are
implemented. The primitive owns synchronization only; it does not persist intent or invoke a
provider. Leases are task-affine. The current Codex adapter creates child tasks for app-server
startup and cleanup, so later composition must use owner-task-mediated admission or restructure
lease ownership and prove child drain; a lease cannot be passed directly to those children. Focused
acceptance: 9 tests pass in `tests/unit/test_product_process_use_gate.py`; scoped Ruff, format, and
mypy checks pass:
`uv run --locked ruff check src/agent_harness/runtime/product_process_use_gate.py tests/unit/test_product_process_use_gate.py`,
`uv run --locked ruff format --check src/agent_harness/runtime/product_process_use_gate.py tests/unit/test_product_process_use_gate.py`,
and `uv run --locked mypy src/agent_harness/runtime/product_process_use_gate.py tests/unit/test_product_process_use_gate.py`.
P2b-2 owner-task mediation is an accepted protocol contract only; its future implementation tests
have not been run. Product wiring, overall P2, and Codex dispatch remain open. See the
[accepted P2b-2 mediation contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation)
and [MASTER_PLAN section 165](MASTER_PLAN.md#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07).

##### M2-P2b-2. Accept owner-task admission mediation contract

Status: accepted offline after independent Sol review on 2026-11-07 with no blocking findings. Source
documentation commits: `a222c37`, `51d5dcb`, and `e847287`. This accepted P2b amendment extends the
bounded admission section through launcher join, exact-unit observation and `OBSERVED`
append/readback; it does not authorize implementation or change fixed-fake startup. Prerequisites:
accepted P2b contract and accepted P2b-1 task-affine gate. Objective: mediate Task and quota scope
creation in the ProductRunner owning task without passing a task-affine lease to adapter children.
Boundary: typed request/reply port, exact launch identity/pin validation, active flock proof and
descriptor lifecycle, parent-owned process lifecycle, cancellation/drain, STOP/Handoff ordering,
proof freshness and lease/Task-lock release. Future implementation acceptance tests (not run):
`test_owner_task_mediates_exact_task_launch_and_holds_gate_through_task_writes`,
`test_owner_task_mediates_quota_launch_with_distinct_observation_identity`,
`test_profile_lock_fd_is_duplicated_and_revalidated_before_spawn`,
`test_metadata_only_lock_identity_refuses_without_active_flock_proof`,
`test_parent_owned_lock_fallback_is_retained_through_scope_lifetime`,
`test_child_reply_exposes_streams_without_process_control`,
`test_stream_close_does_not_terminate_scope`,
`test_app_server_start_uses_parent_owned_process_supervisor`,
`test_adapter_awaits_external_session_close_before_cleanup_request`,
`test_handler_initiated_session_close_is_joined_before_terminal_reply`,
`test_terminal_reply_waits_for_session_join_and_exact_scope_cleanup`,
`test_supervisor_joins_watcher_teardown_and_unit_cleanup`,
`test_parent_admission_returns_after_join_and_observation_while_provider_remains_live`,
`test_stop_waits_through_bounded_join_observation_and_observed_append`,
`test_parent_duplicate_closes_only_after_exact_scope_empty_and_before_cleanup_reply`,
`test_child_original_closes_after_cleanup_reply_and_join_precedes_recovery_lock`,
`test_recovery_lock_waits_for_all_inherited_profile_fds_to_close`,
`test_canceled_request_before_intent_is_rejected_without_journal_or_spawn`,
`test_ambiguous_spawn_or_observed_append_closes_admission_without_retry`,
`test_stop_close_races_queued_and_active_requests_without_handoff_deadlock`,
`test_child_cancel_waits_for_abort_scope_and_task_cleanup_before_lease_release`,
`test_unjoined_child_prevents_proof_consumption_task_writes_and_stop_confirmation`, and
`test_attempt_proof_stays_fresh_until_owner_task_consumes_under_task_lock`. Acceptance must show no
direct child spawn, no detached pump, exact Task/quota identity separation, no Task mutation on
uncertainty, no child-owned scope stop/abort, and no local task or lock release after a recovery
fence while any child/cleanup remains unjoined. The external session owns its private protocol task
group; the adapter child must await `ExternalAppServerClient.close()` outside that group before
requesting parent cleanup, including after a handler-initiated close. The parent owns and joins its
process watcher, teardown, abort, stop, and exact-unit cleanup tasks. A blocked session join prevents
terminal reply, proof consumption, Task writes, and lease release. Recovery lock/proof follows
exact-empty proof, duplicate close, child-original close, child join, and confirmation that inherited
descriptors are gone. Fixed-fake startup and M2-S1/M2-S2/live authority remain closed. Only the
narrow P2b-2a client session, P2b-2f session-join receipt, exact standalone `OBSERVED` readback,
acquisition-backed profile-lock duplication, typed request boundary, and profile-lock capability
bridge described below are implemented; full P2b-2 Product/Codex integration remains open. The
named future implementation acceptance tests have not been run.

##### M2-P2b-2a. Implement external AppServer session boundary

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commits:
`d1113d9`, `6d277db`, `26a2a40`, and `c230bd6`. The focused command
`uv run --locked pytest -q tests/unit/test_codex_app_server_client.py` passed 68 tests. Scoped Ruff
check/format, mypy, `git diff --check`, and ASCII checks passed; the full suite was not run.
Boundary: `src/agent_harness/providers/codex/client.py` and
`tests/unit/test_codex_app_server_client.py` only. `AppServerClient.from_streams()` and
`ExternalAppServerClient` use wrapped stdin/stdout/stderr capabilities. The session receives no
`LaunchSpec`, `ScopeLaunch`, `ProfileLock`, `Process`, raw transport/fd, or process-control API. It
performs initialize and normal JSON-RPC over the supplied streams; external close/failure
drains session tasks and releases wrappers without closing parent-owned physical endpoints or
claiming termination or containment. Handler-initiated close starts teardown without self-wait; a
later adapter/supervisor close joins that handler. Owned-mode spawn and teardown semantics remain
unchanged.
Limit: this does not implement the parent Process supervisor, adapter-side session close/join before
parent cleanup, ProductRunner admission pumping, adapter process-lifecycle split, Task/quota/STOP/
recovery wiring, or Codex startup selection. The session owns its private protocol tasks; accepted
P2b-2 requires the adapter to join them before requesting parent cleanup. Current startup remains
`FIXED_FAKE_V1`; live gates remain closed. The future P2b-2 integration race tests above have not
been run.

##### M2-P2b-2b. Enforce exact OBSERVED append/readback in the standalone launcher

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commits:
`9381420`, `2e22b98`, and `91c9e21`. Boundary:
`src/agent_harness/providers/codex/process_use_launch.py` and
`tests/unit/test_codex_process_use_launch.py` only. After the journaled launcher appends `OBSERVED`,
it now compares the full append acknowledgement and fresh durable readback against the expected
event: process-use ID, sequence, kind, byte-identical payload, SHA-256 digest, and requested
`recorded_at`; it also verifies the exact retained intent/digest and single-event history.
Differences and read errors follow the existing unresolved post-spawn cleanup path and return no
Process. Tests verify corruption of each event field, missing/read errors, one spawn, cleanup and no
retry. The focused command `uv run --locked pytest -q tests/unit/test_codex_process_use_launch.py`
passed 26 tests. Scoped Ruff check/format, focused mypy for source and test files, ASCII and diff
checks passed. The full suite was not run. This is a standalone launcher guarantee only; it does not
implement the parent supervisor, ProductRunner mediation, Task/quota integration, STOP or recovery
wiring, or Codex startup selection. Startup remains `FIXED_FAKE_V1`; live gates remain closed.
See [MASTER_PLAN section 168](MASTER_PLAN.md#168-m2-p2b-2b-exact-observed-append-and-readback-implemented-and-accepted-offline-2026-11-07).

##### M2-P2b-2c. Provide acquisition-backed profile-lock duplication

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commits:
`114bcd7`, `7fd1190`, and `1a8f63b`. Boundary: `src/agent_harness/providers/codex/launch.py` and
`tests/unit/test_codex_profile_lock_capability.py`. Successful `try_lock_profile` acquisition
creates a private witness tied to the open-file description and pinned root/profile/lock identity.
Supervisor duplication revalidates path and OFD identity, reacquires nonblocking exclusive flock
on that exact descriptor, revalidates again, and returns a `ProfileLockDuplicate` compatible with
`ScopeLaunch`. A released, reused, retargeted, or contended descriptor fails closed. When the host
does not support `F_DUPFD_QUERY`, duplication refuses; release retains the held descriptor and
witness rather than closing an ambiguous fd, so callers must not treat that release attempt as
complete. The future supervisor must keep this limitation fail-closed.

The isolated command `uv run --locked pytest -q tests/unit/test_codex_profile_lock_capability.py`
passed 7 tests without importing the user-manager test helper. Scoped Ruff check/format, mypy for
the source and isolated test file, diff and ASCII checks passed. Sol review approved. The full
`test_codex_scope_launch.py` module is not acceptance evidence: one earlier invocation accidentally
ran its import-time user-manager probe and real user-manager-marked tests. Their reported 40 passes
are excluded; the 7 isolated tests are the accepted evidence. See [MASTER_PLAN section 169](MASTER_PLAN.md#169-m2-p2b-2c-acquisition-backed-profilelock-duplication-implemented-and-accepted-offline-2026-11-07).
This slice does not implement the parent supervisor, ProductRunner mediation, Task/quota wiring,
STOP/recovery, or Codex startup selection. No live provider, account, model or paid action occurred.

##### M2-P2b-2d. Define typed owner process-use request values

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commits:
`1d0c419` and `c90d8a7`. Boundary:
`src/agent_harness/runtime/product_process_use_requests.py` and
`tests/unit/test_product_process_use_requests.py` only. The immutable Task and quota launch values
are disjoint: Task requests bind the full `ProviderInvocationKey`, matching Attempt ID and plan
digest; quota requests bind their exact observation ID. Both bind Runtime/generation, capsule,
provider/profile/settings, launch argv/environment/cwd and metadata-only profile-lock identity.
Environment pairs are copied and duplicate or malformed entries are rejected. Generation uses the
canonical positive decimal representation consumed by Product Runtime. Placement exposes only an
`AppServerStreams` container with exact restricted stdin/reader wrappers. Child FINISH/ABORT requests
are distinct from the parent terminal reply, which is RESOLVED-only and requires separate exact
scope-empty and descriptor-order evidence. Unresolved cleanup produces no child-facing reply.

The focused command `uv run --locked pytest -q tests/unit/test_product_process_use_requests.py`
passed 25 tests. Scoped Ruff check/format, mypy for the source and test files, `git diff --check`,
and ASCII checks passed. Independent Sol review approved the corrected implementation. The full
suite was not run.

This is a typed boundary only; it does not implement a request pump, parent process supervisor,
ProductRunner or adapter wiring, Task/quota dispatch, STOP/recovery integration, or Codex startup
selection. Startup remains `FIXED_FAKE_V1`; M2-S1/S2 and live gates remain closed. See
[MASTER_PLAN section 170](MASTER_PLAN.md#170-m2-p2b-2d-typed-owner-process-use-request-boundary-implemented-and-accepted-offline-2026-11-07).

##### M2-P2b-2e. Bridge the owner port to a witnessed profile-lock duplicate

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commit:
`627eead`. Boundary: `src/agent_harness/runtime/product_process_use_requests.py`,
`src/agent_harness/runtime/product_process_use_lock.py`, and
`tests/unit/test_product_process_use_lock.py`. The launch request remains data-only; the owner port
receives the child's witnessed `ProfileLock` as a separate keyword-only borrowed argument. Before
returning a duplicate, the helper binds Runtime, canonical generation, capsule digest, selected
profile, lock path and physical lock metadata to the exact RecoveryCapsuleV2; verifies the source's
acquisition witness/active flock and OFD; and repeats capsule/path/identity checks after duplication.
It never releases the child's original. If an owner-created duplicate cannot be proven released
after a failed recheck, a cleanup error retains that duplicate and reports the uncertainty.

The isolated focused command `uv run --locked pytest -q tests/unit/test_product_process_use_lock.py`
passed 14 tests using disposable profile files and local flock only. Coverage includes wrong
Runtime/generation/capsule/profile/metadata, raw locks, active flock loss, changed lock path, fd
replacement, unsupported OFD checks, independent duplicate lifetime, and exception cleanup. Scoped
Ruff check/format, mypy, diff and ASCII checks passed. Independent Sol review approved the bridge.
The full suite was not run.

This bridge does not retain the source through child cancellation and terminal reply, create the
request pump, supervise a Process/scope, write journal records, wire ProductRunner/Codex, or implement
Task/quota/STOP/recovery lifecycle. Those remain in the P2b-2 integration boundary; startup remains
`FIXED_FAKE_V1`, and M2-S1/S2 and live gates remain closed. See [protocol lock-source clarification](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract),
[MASTER_PLAN section 171](MASTER_PLAN.md#171-m2-p2b-2e-owner-profile-lock-capability-bridge-implemented-and-accepted-offline-2026-11-07).

##### M2-P2b-2f. Require an exact joined-session receipt before owner resolution

Status: implemented and accepted offline after independent review on 2026-11-08. Source commits:
`ddbde2e` and `edb170e`. Boundary: `providers/codex/client.py`,
`runtime/product_process_use_requests.py`, and their focused tests. One exact `AppServerStreams`
instance can be claimed by one `ExternalAppServerClient`; a receipt is issued only after its
session-owned tasks and any recorded handler close have joined. The receipt is bound to that exact
stream-container identity, so unrelated and replaced containers do not match. The base
`AppServerClient` constructor rejects externally managed streams.
`OwnerProcessUsePort.request_resolution` requires the receipt as a keyword-only argument.

The focused command `uv run --locked pytest -q tests/unit/test_codex_app_server_client.py
tests/unit/test_product_process_use_requests.py` passed 94 tests. Ruff lint/format, mypy for the two
touched source modules, `git diff --check`, and ASCII checks passed. Full `uv run --locked mypy src
tests` still reports 24 existing errors; the same errors reproduce on the `develop` baseline
`f7ada62`. The full test suite was not run.

This is an ownership-evidence boundary only. The owner request pump must still compare the receipt
against the exact streams retained for the placement. It does not prove process termination, scope
emptiness, physical endpoint closure, or lock-descriptor ordering, and does not implement parent
supervision, ProductRunner/Codex wiring, Task/quota execution, STOP/recovery, or Codex startup
selection. Startup stays `FIXED_FAKE_V1`; M2-S1/S2 and live gates remain closed. See the [accepted
receipt protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-exact-external-session-join-receipt),
[Codex client contract](CODEX_APP_SERVER_CLIENT.md), and [MASTER_PLAN section 172](MASTER_PLAN.md#172-m2-p2b-2f-exact-external-session-join-receipt-implemented-and-accepted-offline-2026-11-08).

##### M2-P2b-2g. Implement the parent-owned supervisor scaffold

Status: implemented and independently accepted offline on 2026-11-08. Source commits: `a6daf9b`,
`f6c8bb7`, `a744597`, `caecba0`, `7aa2949`, `a8fe53d`, `7e14c03`, and `42d92ca`.
Boundary: `providers/codex/process_supervisor.py`, its focused unit tests, and the retained
`ProcessUseLaunchContext`; no ProductRunner, provider adapter, quota, or Runtime owner wiring.
The supervisor retains the spawned `Process`, parent-owned profile-lock duplicate, and process
watcher. Only the captured owner task may resolve a matching request, and successful-start
resolution requires the opaque join receipt for the exact retained stream container. Cancellation
is deferred while bounded stdin-close and process-watcher work joins; timeout or missing authority
keeps the result `UNRESOLVED` and retains the profile-lock duplicate.

Accept: foreign-task resolution, mismatched request or receipt, pending launch, cancellation,
bounded stdin-close timeout, watcher join, and idempotent result identity are covered. The
supervisor does not request an exact-unit stop, establish fresh cgroup emptiness, release its
duplicate, or send a Product terminal reply. Exact active-owner cleanup authority, exact-unit
observation and stop, fresh cgroup proof, descriptor ordering, ProductRunner request pumping, and
Task/quota/STOP/recovery wiring remain open. Startup remains `FIXED_FAKE_V1`; no live systemd,
provider, model, account, paid, or external action occurs in these checks.

Checks: `uv run --locked pytest -q tests/unit/test_codex_process_supervisor.py
tests/unit/test_codex_process_use_launch.py` (47 passed); focused Ruff lint/format, scoped mypy,
`git diff --check`, and ASCII checks passed. The full suite was not run. See
[MASTER_PLAN section 173](MASTER_PLAN.md#173-m2-p2b-2g-parent-owned-supervisor-scaffold-implemented-and-accepted-offline-2026-11-08)
and the [accepted coordinator contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract).

##### M2-P2b-2h. Implement the standalone owner-task process-use request pump

Status: implemented and accepted offline after independent Sol review on 2026-11-08. Source commits:
`8567d1f`, `09b622c`, `ce43f35`, `fb6f7c5`, `3fc0540`, and `569e66b`. Boundary:
`runtime/product_process_use_pump.py`, `runtime/product_process_use_requests.py`, and their focused
unit tests. The resolved-only reply correction is recorded in [MASTER_PLAN section 175](MASTER_PLAN.md#175-m2-p2b-terminal-cleanup-replies-require-resolved-only-proof-2026-11-08).
The one-shot pump runs one tracked Task or quota child and services a bounded typed request queue
inline in the captured owner task. It validates exact launch placement, request/result identity,
terminal reply identity, and a joined-session receipt for the exact placement streams. A
child-facing terminal reply can only be RESOLVED after cleanup proof; unresolved cleanup produces
an internal no-reply outcome and leaves the child waiting during normal operation. During
cancellation drain, the pump cancels and joins that child without a terminal acknowledgment. A
future Product coordinator must retain its Task lock and generation lease until recovery permits
release; the pump itself owns no lease. Cancellation also drains the queue waiter, including
repeated cancellation and an already-captured resolution message. Completed teardown task
exceptions are observed without changing their stored result.

This is a standalone runtime primitive, not ProductRunner, ProductRuntimeGeneration, Codex adapter,
quota observer, supervisor, or STOP/recovery integration. It creates no provider process, has no
active cleanup authority, proves no scope emptiness, sends no terminal Product reply, and does not
release the Product task lock or generation lease. Startup remains `FIXED_FAKE_V1` and M2-S1/S2 and
live gates remain closed.

Checks: `uv run --locked pytest -q tests/unit/test_product_process_use_pump.py` (18 passed); focused
Ruff lint/format, scoped mypy, `git diff --check`, and ASCII checks passed. Independent review
approved after regressions for queued launches, canceled resolution, waiter cancellation, repeated
owner cancellation, captured ABORT delivery, and completed-task exception observation. The full
repository suite was not run. See [MASTER_PLAN section 174](MASTER_PLAN.md#174-m2-p2b-2h-owner-task-process-use-pump-implemented-and-accepted-offline-2026-11-08)
and the [accepted coordinator contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract).

##### M2-P2b-2i. Specify active-owner process cleanup authority

Status: design contract accepted after independent Sol review on 2026-11-08. No implementation
authority is granted by this card. Boundary: the active Product owner-task cleanup guard and its
interaction with the generation lease, Task lock, owner identity, process-use journal, exact-unit
stop, cgroup proof, descriptor lifetime, terminal reply, STOPPING, and RECOVERY_REQUIRED. The
existing recovery-only `RecoveryStopGuard` is not active-owner authority.

The accepted design requires one owner-task-bound guard bound to the current
`CODEX_PROCESS_BOUND_V1` owner, process identity, resource/provider/settings/capsule pins, lease and
Task lock, exact Task or quota operation, durable process-use intent and `OBSERVED`
InvocationID/ControlGroup. It defines separate
`RUNNING`, exact `STOPPING`, and same-owner `RECOVERY_REQUIRED` permissions. FINISH/ABORT and
session-join receipts do not issue authority. Exact stop is revalidated before action; fresh exact
unit observations bracket a complete empty cgroup snapshot; live cleanup never writes
`PROVEN_EMPTY`. Unresolved cleanup has no terminal reply or lease/lock release. See the [accepted
contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2i-active-owner-process-cleanup-authority-contract).

Accept: Sol review approved issuer, phase transitions, revalidation, cancellation and proof ordering
on 2026-11-08. Clarifications require parent cleanup helpers to join before `RESOLVED`, validate the
manager anchor separately from OBSERVED unit identity, and apply the exact-unit observation
transition matrix. The failure matrix rejects stale/replayed evidence, identity substitution,
unjoined helpers, timeouts, and any unresolved release or terminal reply. This is a design
acceptance only; implementation needs a separate card. Startup remains `FIXED_FAKE_V1`; no live
provider, systemd, account, model, paid, or external action is part of this design review. See
[MASTER_PLAN section 176](MASTER_PLAN.md#176-m2-p2b-2i-active-owner-process-cleanup-authority-design-accepted-offline-2026-11-08).

##### M2-P2b-2j. Expose a scoped Product Task-lock identity capability

Status: implemented and accepted offline after independent Sol review on 2026-11-08. Commits:
`d8288fa`, `7f3ebdb`, and `23b1dad`. Boundary: `core/product_runner.py` and
`tests/unit/test_product_runner.py`; no Runtime owner, Codex, systemd, provider, or process-use
dispatch wiring. While `_lock()` owns its existing Project/Task flock, it yields an opaque
task-affine capability exposing only a copied `TaskKey` and revalidation. Revalidation checks the
current exclusive flock through a retained duplicate witness for the captured lock file and the
witness/path device/inode identity. `_lock()` closes the original numeric descriptor before yielding,
so descriptor reuse cannot retarget capability validation or release. Context exit expires the
capability. It exposes no fd and grants no stop, cleanup, recovery, or provider authority.

Accept: exact identity and in-context revalidation succeed; wrong Task, foreign asyncio task,
post-release, and replaced-path use fail closed; existing nonblocking lock acquisition and release
behavior remains unchanged. Focused ProductRunner tests and scoped locked-tool checks are required.
Evidence: `uv run --locked pytest -q tests/unit/test_product_runner.py` passed 71 tests, including
refusal of direct construction, a lost flock with a competing holder, and original descriptor reuse.
Scoped Ruff lint/format and mypy passed, as did `git diff --check` and ASCII checks. Independent Sol
review approved the final capability design and ran the focused tests plus Ruff/diff checks. The full
repository suite was not run. This prerequisite alone does not issue the active-owner cleanup guard
or change fake-only startup. See [MASTER_PLAN section 177](MASTER_PLAN.md#177-m2-p2b-2j-scoped-product-task-lock-capability-implemented-and-accepted-offline-2026-11-08).

##### M2-P2b-2k. Co-hold the Product Task lock and generation process-use lease

Status: implemented and accepted offline after independent Sol review on 2026-11-08. Commit:
`b73c71f`. Baseline: `5b592f5`. Boundary:
`core/product_runner.py`, `core/product_runner_types.py`, `runtime/product_process_use_gate.py`,
`runtime/product_generation.py`, and focused ProductRunner, gate, and generation tests. Each
`ProductRuntimeGeneration` creates one generation-bound gate and shares it with all fake-only
ProductRunner bindings. `run` and due quota-wait visits acquire its task-affine lease only while the
exact Task-lock capability is held in the same asyncio task, then retain both through the complete
bounded visit and awaited local work. Closed admission returns a read-only `DISPATCH_FENCED`
outcome. STOP closes new lease admission after exact pending-command and RUNNING-owner validation,
immediately before durable `BEGIN_STOP`; an already admitted visit drains. Recovery fences also
close admission while preserving active leases for drain.

Accept: every Project runner on a generation shares its exact gate; Task-lock and lease ownership
match the visit task; a blocking fake visit retains the lease until completion; quota-wait visits
also hold the lease; STOP and RECOVERY_REQUIRED closure reject later visits without Task/Run writes
or fake dispatch; an admitted visit can settle; invalid STOP identity does not close admission.
Startup remains `FIXED_FAKE_V1`. This adds no Codex, systemd, provider, model, account, paid, active
cleanup, or process-stop authority. The existing `ProductRunner.recover()` and
`ProductRunner.reconcile_attempt()` entry points are not wrapped by this lease; coordinating their
RUNNING proof/recovery path before lease admission closes is a separate active-owner recovery slice.
Evidence: the combined focused command passed 216 tests:

```sh
uv run --locked pytest -q tests/unit/test_product_process_use_gate.py tests/unit/test_product_runner.py tests/unit/test_product_runtime_resource_factory.py
```

Scoped Ruff lint, format and mypy, `git diff --check`, and ASCII checks passed. The full repository
suite was not run. A full repository mypy run at this slice's baseline reported 24 `AppServerClient`
generic-annotation errors in 8 files; the same errors reproduced on baseline `5b592f5` and were
corrected by the follow-up type-only change in [MASTER_PLAN section 179](MASTER_PLAN.md#179-m2-full-repository-mypy-restored-after-appserverclient-annotation-fix-2026-11-08).
Sol independently approved the visit coordination with no blockers,
confirming exact Task-lock/lease co-ownership, STOP closure and recovery fencing, and the documented
recovery/reconciliation exclusion. Evidence and review are recorded in
[MASTER_PLAN section 178](MASTER_PLAN.md#178-m2-p2b-2k-generation-lease-and-task-lock-co-held-implemented-and-accepted-offline-2026-11-08).

##### M2-P2b-2l. Gate Product proof-dependent recovery and reconciliation

Status: implemented and accepted offline after independent Sol review on 2026-11-08. Baseline:
`e03fc35`. Source commits: `1e0770d` and `d9eed8d`. Boundary:
`core/product_runner.py`, focused ProductRunner recovery/runner tests, README, and M2 plan records.
With a generation gate configured, `recover()` and `reconcile_attempt()` now acquire the same
task-affine lease under the exact Task-lock capability used by `run` and quota visits. The lock is
revalidated after lease wait. Every process-bound `_recover_attempt` path carries that lease.
Typed boundary resolution remains outside the short admission section; inside admission the runner
re-reads the exact invocation and journal facts, validates the resolved proof against them, and
performs dependent Task/Run writes before STOP admission closure completes. If STOP closes first,
the proof is discarded before dependent writes. Cancellation during the admitted write phase is
deferred in the owning task until the bounded phase settles; write failures are surfaced before
the cancellation is re-raised. Closed queued recovery returns `RECOVERING`, and
closed explicit reconciliation raises `RunnerBlocked` without invoking the boundary or writing.
No-gate standalone ProductRunner behavior remains compatible.

Evidence: `uv run --locked pytest -q tests/unit/test_product_runner_recovery.py tests/unit/test_product_runner.py`
passed 168 tests. Cancellation regressions cover automatic recovery, explicit reconciliation,
Task-lock and lease retention, and write failure during cancellation. Scoped Ruff lint, format and
mypy passed for the three source/test paths; the independent review approved with no blockers.
Documentation structure/link checks, `git diff --check` and ASCII checks passed for the acceptance
record. This does not implement the accepted active-owner
cleanup guard, exact process cleanup, scope-emptiness proof, Codex/Product wiring, or Codex startup
selection. Startup remains `FIXED_FAKE_V1`; S1/S2 and live gates remain closed. See
[MASTER_PLAN section 181](MASTER_PLAN.md#181-m2-p2b-2l-product-recovery-gated-by-generation-lease-implemented-and-accepted-offline-2026-11-08).

##### M2-P2b-2m. Specify owner-held operation binding for active cleanup

Status: contract clarification accepted offline after two independent Sol reviews on 2026-11-08,
with no blockers. Baseline: `5fcd435`. This is design-only and adds no runtime cleanup or live
behavior. The current generation remains fake-only; the active cleanup guard is not implemented.
The source gap is that ProductRunner's owner-held Task/lease context is not connected to a Codex
launch operation, the pump routes resolution IDs and a join receipt without reconstructing the
launch operation, and quota launch requests do not carry their enclosing TaskKey.

Accepted design: before intent or spawn, the exact ProductRunner task owning the generation lease and
Task lock creates a private owner-held operation binding inside bounded `lease.admission()`. That
section covers binding creation, intent/readback, launcher placement/join, exact-unit observation,
and verified OBSERVED readback, then ends; it does not span provider runtime. The binding, lifetime
lease, and Task lock stay with the owner task through operation and cleanup resolution. The binding
pins owner/process and generation, `CODEX_PROCESS_BOUND_V1` basis,
resource/provider/settings/capsule and manager-anchor identities, exact TaskKey, and exactly one
operation identity: full Task invocation/Attempt/plan, or quota-observation ID registered to that
TaskKey. For Task work, invocation Project/Task equals both the enclosing TaskKey and the
Task-lock capability's TaskKey. The object advances through intent, launch/supervisor, exact
OBSERVED readback, placement/restricted-stream/join and descriptor state. The retained manager
anchor is identity evidence only; cleanup must acquire and hold a live capsule-pinned
`PinnedManagerAnchor` with exact-unit stop capability through stop and revalidation, after matching
it to that identity. Never reuse a closed prelaunch anchor. Ambiguous admission remains unresolved
even without placement. The pump remains routing-only. Quota Task identity comes from the enclosing
visit; the child request schema need not change, and cross-Task substitution is refused.

The accepted design requires unresolved work to keep the owner task alive and fenced. It cannot unwind
through the current ProductRunner lease-release `finally` or Task-lock context exit while cleanup,
descriptors or helpers remain unresolved. Resolved cleanup must satisfy the accepted 2i phase,
exact-stop, empty-scope, descriptor and reply/join requirements. This contract clarification does
not claim those mechanisms are implemented or integrate Codex with Product startup.

The two Sol design reviews approved the owner-held object, operation binding and unresolved
retention contract without blockers. Their review scope was documentation only; no code or live
action was reviewed or authorized. No source code changed and no tests were run for this design
acceptance. Future implementation tests must cover foreign task/context
reuse, wrong/inactive lease or Task lock, fixed-fake/recovery-only owners, Task/quota substitution
including cross-Task quota, ambiguous admission before placement, stale/replayed journal and unit
identity, phase and pin changes, STOPPING cancellation provenance, cancellation, no-reply
lock/lease/descriptor retention, and release/reply ordering. Offline fake profile/systemd/process
fixtures only. Startup remains `FIXED_FAKE_V1`; no live provider, systemd, account, model, paid
action, or active cleanup claim is made. See the [accepted owner-held binding
clarification](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#m2-p2b-2m-owner-held-active-operation-binding-clarification).

##### M2-P2b-2n. Integrate an owner-held Product operation coordinator

Status: accepted offline after independent Sol review on 2026-11-08. Baseline: `1c46fc1`.
ProductRunner Task invocation and due quota observer callsites can use an owner-task coordinator
while the same asyncio task retains its exact Task-lock capability and generation process-use
lease. Owner-held bindings
distinguish full Task invocation/Attempt/plan identity from quota observation identity registered
to the enclosing TaskKey. The child receives only a request facade; launch callbacks return typed
placement, supervisor, intent, exact `OBSERVED` journal evidence and manager-anchor identity, all
validated inside bounded `lease.admission()`. Admission ends after verification; the owner
binding and lifetime scopes remain held through operation resolution.

Retained pump mode keeps unresolved operations pending in the owner task. Cancellation drains the
child and services its exact ABORT request; no terminal reply is synthesized. The pump creates the
child under a fresh context and passes a queue-only request channel, so owner binding/lease/Task-lock
state is absent from the child context. Runtime, generation, capsule, provider, profile, settings
and actual held profile-lock pins are checked inside admission before the launch callback. Closed
admission and pre-handler cancellation refuse without intent/spawn; pre-handler cancellation still
propagates as `CancelledError`. A process-bound quota observer that lacks either owner-port
argument is refused before invocation.
ProductRuntimeGeneration validates its owner/resources and supplies no coordinator for the current
`FIXED_FAKE_V1` generation. Tests explicitly inject an offline fake coordinator to exercise the
ProductRunner Task and quota callsites; the fixed-fake startup test asserts generation runners
hold no coordinator. These tests do not prove systemd behavior or scope emptiness.
Active cleanup, exact stop, empty-boundary proof, supervisor-backed terminal reply, Codex startup
selection, provider/model/account/paid use and live gates remain out of scope.

Evidence: `test_product_owner_operation.py` covers resolved cancellation retention, quota
registration/refusal, child context and port isolation, seven pin-mismatch zero-handler cases,
closed-admission refusal, pre-handler cancellation unwind, foreign-owner/mismatched and expired
Task locks, wrong-generation lease, Task/quota substitution, lease-before-lock release, and an
isolated ambiguous-launch probe that observes the Task lock and lease retained before terminating
only its disposable owner process. Pump tests cover early child exit/failure after placement,
unresolved child reply, and cancellation draining. The combined focused owner-operation,
request-pump, ProductRunner and resource-factory suite passed 246 tests; scoped Ruff, format and
mypy passed. Diff, ASCII and docs checks pass. The implementation is accepted offline. See
[MASTER_PLAN section 183](MASTER_PLAN.md#183-m2-p2b-2n-productrunner-owner-operation-coordinator-accepted-offline-2026-11-08).

##### M2-P2b-2o. Issue the active cleanup guard and exact-unit stop

Status: implemented and accepted offline after independent Sol review on 2026-11-08. Baseline:
`8769c41`. The private Product owner coordinator issues an active cleanup guard only from its
retained owner binding after exact resolution request and external-session join receipt. A concrete
generation-owned source revalidates the current owner lock/process/control phase, process-use
lease, Task lock, resource/provider/settings/capsule pins, and exact current intent/OBSERVED journal
record. The active-only stop path acquires its own capsule-pinned live manager anchor, compares it
to the retained manager identity, validates exact OBSERVED unit identity, and rechecks the lock,
phase, journal and manager after awaited anchor validation immediately before stop. A stop attempt
is one-shot. Uncertainty retains the binding, lease, locks and anchor. `RecoveryStopGuard` and
`request_stop_exact_unit` remain recovery-only.

Evidence: the combined focused owner-operation, stopper and Product resource-factory suite passed
162 tests before the final targeted regressions; the latest verifier/guard/stop regression set
passed 4 tests in 1.83s. Scoped Ruff, format and mypy passed for five Python files; diff and ASCII
checks passed. Sol approved the race corrections with no remaining blocker. This offline seam does
not add cgroup emptiness proof, descriptor release, or full Task/quota/STOP/recovery composition.
Resolution callbacks with the generation source cannot send terminal RESOLVED without the later
2p proof. Startup remains `FIXED_FAKE_V1`; no process-bound START selection or live systemd,
provider, account, model or paid operation is enabled. See [MASTER_PLAN section 184](MASTER_PLAN.md#184-m2-p2b-2o-active-cleanup-guard-and-exact-stop-implemented-and-accepted-offline-2026-11-08).

##### M2-P2b-2p. Prove exact scope emptiness and compose terminal resolution

Implemented and accepted offline after independent Sol review on 2026-11-08. The owner coordinator
requires the exact joined session and retained OBSERVED identity, resolves the supervisor, requests
the exact-unit stop when needed, joins the retained process wait, then validates two exact-unit
observations around a complete cgroup subtree snapshot under the pinned manager anchor. Only an
empty, identity-matched proof allows output settlement and terminal resolution. The supervisor
drains both output readers to EOF, closes their transports, and joins the retained output and
process-wait tasks under the cleanup bound. The coordinator revalidates owner/task/lease, held
profile lock, phase, journal and manager anchor after this await and before synchronously releasing
the supervisor duplicate and manager descriptors. Cancellation, phase changes, timeout or failed
proof retain the unresolved binding and withhold terminal reply and descriptor release.

Evidence: the focused supervisor, owner-operation and Product resource-factory suite passed 184
tests. The exact independent review order passed 87 tests. Scoped Ruff check, Ruff format check and
mypy passed for the eight changed Python files; `git diff --check` and ASCII checks passed. Sol
approved with no blocking findings. The full repository suite was not run. This remains an offline
seam: Product startup stays `FIXED_FAKE_V1`; process-bound START selection, P3 installed-child
recovery acceptance, live systemd/provider, account, model and paid operations remain closed. M2
remains open. Do not create or start M3 as part of this slice.

##### M2-P2b-2q. Route the Codex Task adapter through owner process-use requests

Implemented and accepted offline after independent Sol review on 2026-11-08. When an owner port is supplied with the complete
V2 capsule and journal settings, the Task adapter binds the launch request to the invocation,
Attempt, exact ProductRunner plan digest, candidate generation, retained capsule/settings digests,
prepared launch argv/environment/cwd and held profile lock. It uses only the restricted streams
from the owner, joins the external AppServer session, then requires an exact matching RESOLVED
reply before returning a normal result. Both port requests execute inline in the tracked child
task. An entered launch without placement and any missing/mismatched resolution retain the child
profile lock; only the pump's typed pre-handler refusal/cancellation releases it as proven no
launch. Errors do not fall back to child process spawning or profile-only cleanup. Standalone
calls without an owner port keep their existing path. The adapter preserves the exact typed
pre-handler cancellation through lock cleanup. The pump waits for the tracked child despite
repeated parent cancellation, then propagates cancellation only after the child has released its
profile lock. Cleanup errors remain visible; generic CancelledError remains ambiguous and does
not release the lock.

Evidence uses only the fake app-server through a fake owner process-stream port. The focused
process-use pump plus Codex adapter/runner suites passed 238 tests, including real parent-task
cancellation with child cleanup before outer propagation, adapter classification of typed
pre-handler cancellation and source-lock release, repeated cancellation during paused cleanup,
cleanup RuntimeError propagation, unresolved classification when child cancellation leaves the
source lock held, real ProductProcessUseRequestPump channel launch/resolution, failed-resolution
lock retention, and generic/entered cancellation cases.
`uv run --locked ruff check .`,
`uv run --locked ruff format --check .` (393 files) and `uv run --locked mypy src tests`
(269 source files) passed. The full repository pytest suite was not run. Independent Sol review approved the Task-side
slice after reproducing the canceled-child/held-lock probe and running 8 focused cancellation
regressions. This does not wire ProductRuntimeGeneration or Codex startup selection, mediate quota,
implement P3 installed-child recovery, or close S1/S2/live admission.

##### M2-P2b-2r. Select immutable owner pins by exact Project/profile

Status: independently reviewed and accepted offline on 2026-11-08. The coordinator accepts either
the existing single-pin API or a frozen pin set keyed by exact Project/profile membership. Task and
quota operations resolve the matching pins before binding or child/handler invocation; each
binding retains its own selected pins while shared coordinator state remains unchanged. Entries
must share owner/process/basis/resource/settings/provider and exact capsule identity. Focused tests
passed 96 cases and independent Sol review added multi-mapping probes. This slice does not wire
ProductRuntimeGeneration, Codex quota, START, or live process use.

##### M2-P2b-2s. Route Codex quota observation through the owner process-use port

Status: independently reviewed and accepted offline on 2026-11-08. ProductRunner composition
forwards the exact owner port and observation ID into a quota owner path. The path validates
process-use capsule/settings and the held profile lock, prepares the launch and verifies auth
identity, then requests placement only through the owner. It observes quota only through the
returned restricted streams, closes and joins that protocol session, and sends exact FINISH/ABORT
resolution. The lock is released only for a prelaunch refusal or exact owner RESOLVED; ambiguous or
unresolved outcomes retain it. Handler-entered reserved refusal/cancellation sentinels are treated
as unresolved. Standalone scoped quota observation is used only when both owner arguments are
absent. Focused quota, runner and owner-operation suites passed 173 tests; independent Sol review
approved the path and sentinel handling. This slice does not wire ProductRuntimeGeneration, START,
controller or live actions.

##### M2-P2b-2t. Add a private offline ProductRuntimeGeneration test-composition seam

Status: implemented and accepted offline after independent review on 2026-11-08. Direct construction
may inject only a private fake owner composition for offline tests. ProductRuntimeGeneration derives Codex adapter
and quota settings from its opened resources, checks the exact process-bound owner, resource and
provider digests, retained capsule, and complete Project/profile pin membership before constructing
any runner. Every Project runner shares one coordinator, generation gate, dispatch handoff, immutable
pin set, and derived Codex adapter/quota composition. The coordinator retains the concrete
generation operation source. Typed test boundary callbacks are scoped to the exact context and
Project/profile and are forced to refuse emptiness; they cannot establish cleanup. Ordinary
resource factory composition, startup, controller, commands, and parent selection remain
FIXED_FAKE_V1. This seam does not establish successful active cleanup, installed-child recovery,
process-bound START, or live execution.
Evidence: the focused composition regressions passed 9 tests; the complete
`test_product_runtime_resource_factory.py` suite passed 153 tests, owner-operation tests passed 25,
and Codex runner/quota tests passed 148. Full Ruff lint and format checks plus mypy for 270 source
files passed. Full repository pytest was not run. See [MASTER_PLAN section 196](MASTER_PLAN.md#196-m2-p2b-2t-private-generation-composition-test-seam-accepted-offline-2026-11-08).

##### M2-P2b-2u. Exercise one generation Task through the owner coordinator offline

Status: independently reviewed and accepted offline on 2026-11-08. One Task runs through a
ProductRuntimeGeneration-built ProductRunner and its shared owner coordinator. A test adapter
receives the ProductRunner request and Attempt, submits a typed generation-pinned launch request,
and requests correlated ABORT resolution after inert session streams join. A synthetic durable
`OBSERVED` event supplies the owner evidence. The test verifies exact Project/profile and
invocation/Attempt binding, selected generation and capsule pins, launch plan digest, the joined
session receipt, and retention of the unresolved binding, Task/profile locks, and generation lease.
The forked test child bounds the intentionally pending visit and its process-held locks.

This is a ProductRunner-to-coordinator route probe. Its instrumented adapter does not call
`CodexAppServerAdapter.execute`; it does not establish boundary proof, successful cleanup, unit or
cgroup emptiness, host containment, process-bound START selection, or live execution. The injected
boundary callback is not called. No provider process, model turn, account action, or external write
ran.

Evidence: `uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py` passed
158 tests. The focused test passed 1 test with 157 deselected. Ruff lint and format checks for the
touched test plus `git diff --check` passed. Full repository pytest and mypy were not run. See
[MASTER_PLAN section 207](MASTER_PLAN.md#207-m2-p2b-2u-generation-task-coordinator-route-accepted-offline-2026-11-08).

##### M2-P2b-2v. Exercise the generation-derived Codex Task adapter offline

Status: independently reviewed and accepted offline on 2026-11-08. Baseline: `70c5e45`.
Depends on accepted P2b-2q, 2t and 2u. Boundary: the new
`tests/unit/test_product_generation_codex_owner_integration.py` and, only if needed, a minimal
test-fixture extension in `tests/unit/test_product_runtime_resource_factory.py`; no product source,
startup selection, or live admission changes.

Result: one Task from a ProductRuntimeGeneration-built ProductRunner uses its generation-derived
`CodexAppServerAdapter` through the owner coordinator against only the repository fake AppServer.
The test verifies the typed launch and correlated joined-session resolution, then exercises the
conservative unresolved path. Ordinary Product startup stays `FIXED_FAKE_V1`.

Evidence: the generation-derived `CodexAppServerAdapter.execute` uses only the owner port for
process placement and resolution against the repository fake AppServer. Assertions bind Task,
Attempt, invocation, Project/profile and generation/capsule pins, plan digest and joined-session
receipt. The fixture resolves the correlated FINISH request, then the generation refuses final
settlement because the injected supervisor is not an accepted cleanup supervisor. The Task visit,
Task/profile locks and generation lease remain held, and the boundary callback is not called. The
parent bounds and cleans up both test processes.

This does not establish successful boundary proof, process emptiness, host containment, process-bound
START selection, or live operation. No real provider or systemd process, live model turn, account
action, paid operation or external write ran; the fixture simulates the provider turn locally. The
ordinary Product startup basis remains
`FIXED_FAKE_V1`.

Verification: `uv run --locked pytest -q
tests/unit/test_product_generation_codex_owner_integration.py tests/unit/test_codex_adapter.py
tests/unit/test_codex_product_runner.py tests/unit/test_product_runner.py` passed 277 tests;
`uv run --locked pytest -q tests/unit/test_product_runtime_resource_factory.py` passed 158 tests;
`uv run --locked mypy src tests` passed for 271 source files; full Ruff lint and format checks,
`git diff --check`, and the ASCII check passed. Independent read-only review approved this bounded
claim. No product source changed. See [2u prior evidence](MASTER_PLAN.md#207-m2-p2b-2u-generation-task-coordinator-route-accepted-offline-2026-11-08).

#### M2-P2b-2w. Prepare code-owned process-bound ProductRuntime composition

Status: implemented and independently approved offline on 2026-11-09. Commits: `88b15ac` and
`0f94798` on `feat/m2-p2-process-bound-start`.
Boundary: `runtime/product_generation.py`, `providers/codex/process_use_launch.py`, and their focused
tests. A private async factory derives Codex settings, the complete Project/profile pin set, owner
coordinator and typed boundary context from the current process-bound owner, exact provider digest
and retained RecoveryCapsuleV2. It captures `prelaunch_manager_root`, retains its ManagerAnchorSnapshot
in owner pins, then revalidates and closes the anchor before binding ProjectRunners. Task/quota
launch contexts carry this snapshot; `journaled_spawn_scoped` compares the fresh snapshot with the
pin before persisting intent or spawning. Without an expected snapshot, existing non-Product
journaled-launch behavior is unchanged.

The launch handler validates launch inputs and the held capsule-pinned profile lock, builds the
existing ScopeLaunch and ProcessScopeSupervisor, then validates exact intent and sequence-1 OBSERVED
readback. Resolution delegates cleanup to the accepted ProductOwnerOperationCoordinator. The typed
Task boundary refuses because no accepted current-pass recovery evidence source is wired into this
factory. This factory is not selected by the parent controller, normal Product API, CLI or
environment; startup remains FIXED_FAKE_V1.

Evidence: the composition probe uses an injected offline supervisor that captures exact launch
inputs, writes typed intent and OBSERVED to a disposable SQLite journal, and returns fake streams; no
process is started. The changed-manager regression test refuses before journal intent and spawn.
`test_codex_process_use_launch.py` passed 27 tests, and the focused resource-factory composition and
START selector passed 3 tests (157 deselected). Scoped Ruff lint/format, full mypy (271 source files),
`git diff --check`, and ASCII checks passed using the existing Python 3.13.12 project environment.
`uv run --locked` could not resolve dependencies because DNS was unavailable. A full
resource-factory module run stalled after 43 tests at
`test_runner_refuses_missing_snapshot_pin_before_workspace_creation`; that same test also stalled
when run alone on unchanged `develop`, so the full module is not acceptance evidence. Independent
re-review approved the manager-anchor fix. No systemd/provider process, live model turn, account
action, paid operation or external write ran.

This is partial P2 evidence only. Process-bound START selection, recovery-backed typed Task boundary,
installed-child recovery, and full P2/P3 acceptance remain open. See [MASTER_PLAN section 213](MASTER_PLAN.md#213-m2-p2b-2w-private-process-bound-owner-composition-accepted-offline-2026-11-09).

#### M2-P2b-2x. Exercise private offline process-bound child startup

Status: implemented and independently approved offline on 2026-11-09. Commits: `ec47def`,
`3fbeffe`, and `9b27d22` on `feat/m2-p2-startup-selection`.
Boundary: `runtime/product_startup.py` and focused resource-factory/startup tests. For a durable
pending START, startup verifies the launch binding and immutable V2 capsule membership before
ClaimStart. After READY it composes the child from opened Product resources and retains the owner
lock. This path requires an explicit private offline manager-capture injection; the ordinary
command service and CLI do not provide one. A Codex basis arriving through the CLI therefore
refuses before claim. The existing FIXED_FAKE_V1 startup path remains unchanged.

Evidence: five focused startup/composition tests passed, including missing-injection and invalid
membership refusal before claim, successful offline composition after READY, and post-claim
composition failure entering RECOVERY_REQUIRED while releasing local resources. The test manager
is injected and does not observe or act on the host. Independent review approved the private
injection boundary. No systemd/provider process, live model turn, account action, paid operation, or
external write ran. Scoped Ruff/format, full mypy (271 files), `git diff --check`, and ASCII checks
passed before the final test-only consolidation; the focused five-test selector passed after it.

This is not parent/controller selection or production Codex startup. Recovery-backed typed Task
boundary, installed-child recovery, full P2/P3 acceptance, and M2 live gates remain open. See
[MASTER_PLAN section 214](MASTER_PLAN.md#214-m2-p2b-2x-private-offline-process-bound-child-startup-accepted-2026-11-09)
and the [startup protocol note](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-private-offline-process-bound-start-test-path).

Implementation follow-up: the source wires the complete private composition through parent
registration, fixed child bootstrap, startup validation, generation launch, active cleanup, and
abandoned recovery. It retains the concrete supervisor and real proof writer. The fake AppServer
fixture now reports normalized effective sandbox settings for the two supported request modes and
rejects unknown modes. Nine focused composition tests pass; scoped Ruff, mypy and diff checks pass.
A source-external Python 3.13.12 installed-wheel `-I` test proves private child START, empty
environment, and idle-owner STOP/drain. With the fixture fix installed, a private process-bound
child dispatched one test-only fake Codex Task to `WAITING_FOR_APPROVAL`; its invocation receipt was
`SUCCEEDED`. The first active STOP probes inside the managed sandbox timed out because
`asyncio`'s self-pipe `socket.send()` returned `PermissionError`; asyncio suppressed that error and
the selector did not wake for the shutdown callback. The same disposable fixed-fake probe outside
the managed sandbox resolved STOP, exited the owner with code 0, and released the lock. Task and
quota process-use histories each have one exact `OBSERVED` event and no `PROVEN_EMPTY` on this clean
STOP path. In a separate probe, terminating the owner after the fake Task reached review and then
starting again resolved recovery, appended `PROVEN_EMPTY` for both Task and quota records, started
generation 2, and then stopped it with exit code 0 and an available lock. The Task remained
`WAITING_FOR_APPROVAL`. `test_installed_wheel_private_active_task_stop_and_interrupted_recovery`
now covers both a clean active Task STOP in generation 1 and interrupted active Task recovery in
generation 2; it passed once outside the managed sandbox. Recovery appends `PROVEN_EMPTY` for the
Task and quota records, starts generation 3, and the test stops it with exit code 0. It skips when
run from source or when sandbox policy blocks socketpair writes. This is one recovery scenario, not the full
P3 crash/refusal matrix or host process-containment proof. Full refusal-path coverage remains open.
New checks cover exact pending START and fake executable
validation before recovery, exact PID/start-time observation and signaling, cancellation-settled
process cleanup with pipe EOF, and full profile inventory refusal on unknown entries. The wheel was
built offline with locked Hatchling 1.27.0 from the machine cache; no dependency substitution was
made. This is partial evidence and closes no P2 or P3 criterion. See [MASTER_PLAN section
222](MASTER_PLAN.md#222-m2-p2-offline-child-composition-implementation-in-progress).

#### M2-P2b-2y. Accept the active-generation Task-boundary recovery-pass contract

Status: contract amendment independently accepted offline on 2026-11-09; no implementation is
accepted.
The generation Task boundary remains fail-closed. The proposal separates ordinary live cleanup
from active Task/Attempt recovery. After the exact cleanup reply, descriptor closure and child/helper
joins, the recovery pass acquires the distinct capsule-pinned profile recovery lock, takes fresh
manager/unit/cgroup evidence, validates the complete stable journal, and appends/readbacks the exact
`PROVEN_EMPTY` event. A one-use capability then binds that exact event to the owner visit, Task lock,
generation lease and invocation, and must be consumed by an issuer-backed port under generation
admission before proof-dependent Task writes.

The accepted amendment keeps durable `PROVEN_EMPTY` unavailable to ordinary success/abort cleanup;
the distinct active recovery pass may append it under its fresh profile recovery lock. It must not
infer Task success from `RESOLVED` or bypass normal prior-generation recovery after process death.

Implementation review must verify both cleanup reply ordering and the later profile-recovery-lock
pass, fresh evidence and stable journal, exact append/readback, lock retention through issuer-backed
single-use consumption under admission, no issuance for quota or unresolved paths, owner/Task/Attempt
revalidation, STOP and cancellation races, and recovery fallback. The runtime remains fail-closed.
See the [accepted protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-active-generation-task-boundary-recovery-pass-contract).

Implementation progress: a standalone private recovery path now selects exactly one retained Task
process use by `ProviderInvocationKey`, validates the complete generation journal, and retains the
capsule-pinned profile recovery lock through its async session context. It refuses an active unit and
requires prior owner cleanup. It writes no other pending profile record and rechecks full generation
membership after target append before consumer entry. The legacy batch API remains a wrapper that
releases its lock before returning. A typed result-consumer callback can also revalidate the held
lock. This does not establish
RUNNING-owner authority, completed cleanup, issuer capability, admission wiring, or ProductRuntime
behavior. Batch recovery remains compatible.

#### M2-P2b-2z. Consume typed boundary candidates under generation admission

Status: implemented and independently approved offline on 2026-11-09. The issuer and active
recovery pass remain open. Boundary: `core/product_runner.py`,
`core/product_runner_types.py`, and focused ProductRunner tests. ProductRunner accepts an optional
typed proof-consumer port only alongside a typed boundary and generation process-use gate. Automatic
Attempt recovery and explicit reconciliation call the consumer under lease admission after fresh
Task/Attempt/invocation checks and before proof-dependent Task writes. A false or raised consumer
refuses the write; a STOP admission closure before consumption does not call the consumer. Existing
typed recovery callers without a consumer retain their behavior. No ProductRuntime generation is
wired to this port, so the active-generation boundary remains fail-closed.

Evidence: `test_product_boundary_proof_consumer.py` passed 5 tests covering automatic recovery,
explicit reconciliation, consumer refusal/exception, STOP-before-admission, and configuration
pairing. Scoped Ruff check/format, mypy for the four changed Python files, `git diff --check`, and
ASCII checks passed. The integration tests added to `test_product_runner_recovery.py` were not run to
completion: a focused existing typed-recovery selector stalls on unchanged `develop` in this
environment. Those tests are not acceptance evidence. Independent review approved the isolated
consumer-port slice and confirmed that no issuer or generation wiring was added.

This slice implements only the under-admission consumption hook. It does not implement the issuer,
profile recovery-lock pass, fresh `PROVEN_EMPTY` evidence, or active-generation Task-boundary proof.
See [MASTER_PLAN section 216](MASTER_PLAN.md#216-m2-p2b-2z-productrunner-proof-consumer-gate-implemented-offline-2026-11-09)
and the [2y recovery-pass contract](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-active-generation-task-boundary-recovery-pass-contract).

#### M2-P2b-2aa. Wire active Task recovery to the private owner composition

Status: implemented and independently approved offline on 2026-11-09. Source commit: `56de690`.
Boundary: the private
process-bound owner composition, Codex exact-invocation recovery session, ProductRunner admission
consumer, and owner-visit cleanup finalizer. Ordinary startup remains `FIXED_FAKE_V1`.

After the exact owner cleanup resolves, the coordinator retains a same-visit cleanup witness only
after child/helper joins, output finalization, and release of launch-owned profile resources. The
active Task boundary claims that witness once and requires RUNNING owner authority, open admission,
the exact Task invocation, and unchanged owner/provider/capsule pins. It runs the exact-target
profile recovery session without stop authority, retains its caller fence and profile lock through
the ProductRunner consumer, and rechecks the complete generation journal and selected terminal
`PROVEN_EMPTY` record under admission. Session finalizers run before the Task lock and generation
lease are released.

Focused tests exercise real SQLite-backed OBSERVED-to-PROVEN_EMPTY generation validation, owner
cancellation refusal, coordinator witness issuance and claim-once behavior, foreign-task and replay
refusal, exact candidate consumption, STOP during recovery and before consumption, recovery-session
release on cancellation, and finalizer ordering. The focused authority, candidate, recovery,
finalizer, and private-composition selector passed 31 tests. Scoped Ruff, format, mypy, diff and ASCII
checks passed. No provider process, systemd action, live model turn, account action, paid operation,
or external write ran.

This is private offline composition evidence. It does not add process-bound START selection, enable
the Codex basis through the CLI, complete installed-child recovery, or close P2/P3 and M2 live gates.
See [MASTER_PLAN section 219](MASTER_PLAN.md#219-m2-p2b-active-task-boundary-recovery-wired-offline-2026-11-09).

#### M2-P2b-2ab. Refuse unknown process inventory and retry the same recovery START

Status: implemented and independently approved offline on 2026-11-09. Test-only boundary:
`tests/unit/test_product_process_controller_recovery.py`.
After a fake Task reaches `WAITING_FOR_APPROVAL` in generation 2, the owner process is terminated
and an unknown entry is added to its profile process inventory. The exact recovery START remains
PENDING, generation 2 remains `RECOVERY_REQUIRED`, the owner lock is AVAILABLE, and the Task and
quota process-use histories retain their exact `OBSERVED` events without `PROVEN_EMPTY`. After the
unknown entry is removed, retrying the same START recovers generation 3, appends exact empty proofs
for both records, preserves both Task states, and stops cleanly.

Verification on 2026-11-09: the installed-wheel selector passed once outside the managed sandbox
(`1 passed, 19 deselected`); scoped Ruff check/format, mypy, and `git diff --check` passed. The test
does not add production behavior or establish host containment. This closes only the unknown
profile-inventory refusal/retry evidence; P2/P3 acceptance remains open. See [MASTER_PLAN section
223](MASTER_PLAN.md#223-m2-p2b-2ab-unknown-profile-inventory-refusal-and-retry-tested-offline-2026-11-09).

### M2-P3a. Relaunch after fresh abandoned-owner inspection

Status: independently reviewed and accepted offline on 2026-11-08. Baseline: `aa5e791`.
Boundary: extend only the fixed-fake parent controller's launch eligibility. The controller uses a
fresh exact inspection of the pending START, Runtime head, retained owner process and owner lock.
It may launch a recovery child for a supported abandoned owner only when the process is ABSENT or
DIFFERENT_IDENTITY and the lock is AVAILABLE. MATCH, UNKNOWN, CONTENDED and UNKNOWN lock evidence
refuse launch. Exact prior START/STOP command references remain in the journal; the parent never
clears or recovers them. The child reacquires the lock, rereads resource/state pins, runs existing
abandoned-generation recovery, then claims the new generation. Startup remains FIXED_FAKE_V1.

Evidence: the P3a controller tests cover exact prior STOP and interrupted START references,
completed recovery-only FAILED retry, same-PID/different-start-time identity, MATCH/UNKNOWN/lock
refusal and expired START. The full new module, including the wheel smoke, passed 9 tests. The
existing controller/startup selection passed 32 tests. The serial external wheel smoke built
and installed the wheel into a clean Python 3.13.12 environment outside the checkout and drove
generation 1 kill plus generation 2 recovery through `ProductRuntimeProcessController`. It verified
the package import path, owner history STARTING/RUNNING/RECOVERY_REQUIRED/FAILED, the old START's
UNKNOWN outcome and the new START's successful generation-2 acknowledgment, stable Task/Run identity
and state, stable workspace binding, and zero Steps/Attempts/provider invocations in this fixture.
These facts do not prove process-tree containment or a real provider turn. Scoped checks
and final test counts are recorded in [MASTER_PLAN section 186](MASTER_PLAN.md#186-m2-p3a-abandoned-owner-relaunch-and-installed-wheel-smoke-accepted-offline-2026-11-08).

Independent review approved the bounded relaunch/claim gate and verified the recovery tests,
including the external-wheel smoke, plus Ruff, mypy and diff checks. At the P3a baseline,
`recovery_only=true` with a `RECOVERY_REQUIRED` owner was refused. The narrow fixed-fake
partial-proof retry is now separately accepted in P3b; the rest of full P3 remains open.

This is only the abandoned-owner relaunch/claim slice. The complete P3 crash/containment matrix,
cancellation and broader STOP/drain requirements, unknown-effect parking and UNVERIFIED host
handling remain open. The partial-proof retry is separately accepted in P3b and the bounded
Task-closure STOP/drain probe in P3c. No process-bound START selection, Codex, systemd, provider,
account, model, paid action or M3 behavior is enabled.

### M2-P3b. Retry after a partial recovery proof

Status: implemented and accepted offline after independent review on 2026-11-08; full P3 remains
open. Extend the exact fixed-fake controller gate
to relaunch a fresh recovery child when the pending START still matches the head generation and a
`recovery_only=true` owner remains `RECOVERY_REQUIRED`. Process evidence must still be exactly
ABSENT or DIFFERENT_IDENTITY, the owner lock must be AVAILABLE, and any retained prior START/STOP
references must match the old owner. The parent only decides whether to launch; the child owns
recovery and sealing.

Evidence: controller tests allow a recovery-only owner with a valid prior STOP and prior
START reference and refuse MATCH, UNKNOWN, CONTENDED/UNKNOWN lock, and mismatched references. The
external-wheel fixed-fake fixture creates a DISPATCHED Attempt, corrupts a Task receipt on page 2,
and records a durable UNKNOWN Attempt revision during page-1 recovery before the page-2 failure.
Automatic RUNNER reconciliation later leaves the current Attempt FAILED. The bounded history
assertion is recorded in [MASTER_PLAN section 201](MASTER_PLAN.md#201-m2-p3b-exact-unknown-revision-history-assertion-accepted-offline-2026-11-08).
The same pending START remains PENDING and the owner remains RECOVERY_REQUIRED across a second
failed scan; Task, Run and workspace facts stay unchanged across that retry. After repairing the
disposable receipt, a fresh child resumes the proof idempotently, seals the old owner FAILED only
after full scan success, and claims generation 2. The exact focused command and results are recorded
in [MASTER_PLAN section 188](MASTER_PLAN.md#188-m2-p3b-partial-proof-restart-accepted-offline-2026-11-08).

This evidence does not close the remaining P3 crash/containment matrix, cancellation or broader
STOP/drain requirements, unknown-effect parking or UNVERIFIED host handling. No Codex process-bound START selection, live
systemd/provider, account, model, paid action or M3 behavior is enabled. The current [M2-S1a
evidence](MASTER_PLAN.md#187-m2-s1a-codex-auth-file-metadata-preflight-accepted-offline-2026-11-08)
remains separate from this fixed-fake P3 slice.

### M2-P3c. Drain terminal-Run Task closure during STOP

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Boundary: extend only the installed-wheel fixed-fake smoke; production source is unchanged. After
generation 2 is RUNNING, the fixture holds the target Task lock while changing a Task with a
terminal FAILED Run from WAITING_FOR_APPROVAL to RUNNING and opening a SQLite write transaction.
It releases the Task lock while retaining the transaction. The installed child selects that Task
and holds its Task lock while the closure cannot write. A 250 ms STOP times out with the command
PENDING, owner STOPPING, matching child process and contended Runtime lock. A synthetic pending
START record is rejected by the private controller launch predicate under that inspection; this
does not exercise public START registration or claim an end-to-end refusal. After the transaction
is released, the child closes the Task as FAILED, confirms STOP, exits and releases the Runtime
lock. The fixture verifies zero Attempts and provider invocations.

Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
installed_wheel_controller_recovers_partial_proof_and_drains_stop` passed 1 test with 15
deselected. Ruff lint, format and `git diff --check` passed. Independent read-only review approved
the bounded STOP/drain evidence and the narrowed launch-predicate claim. No live provider, account,
model or paid operation ran. This does not cover cancellation, process containment, unknown-effect
parking, UNVERIFIED host handling or the complete crash matrix. See [MASTER_PLAN section 200](MASTER_PLAN.md#200-m2-p3c-installed-fixed-fake-stop-drains-terminal-run-task-closure-2026-11-08).

### M2-P3d. Recover after child death during pending STOP

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Baseline: `4bce72a`. Boundary: extend only the installed-wheel fixed-fake recovery fixture; no
production source changes. The generation-1 child holds the target Task lock while a terminal
FAILED Run's Task closure is blocked by a parent SQLite write transaction. STOP remains PENDING
with the owner STOPPING, exact child MATCH and Runtime lock CONTENDED. After killing that child,
STOP is still PENDING, the owner remains STOPPING, process observation is ABSENT, the owner lock is
AVAILABLE, and the controller does not treat STOP as successful. The Task remains RUNNING without
closure; the Run remains FAILED with zero Attempts and no provider invocation.

After releasing the TaskStore transaction and lock probe, a fresh START recovers generation 2 and
reconciles the retained STOP to UNKNOWN. The Run remains FAILED without Attempts or invocation,
and generation 2 then completes STOP with owner STOPPED and the owner lock AVAILABLE. The test does
not assert Task state after restart because the replacement scheduler may visit it immediately.
Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
Ruff lint, format and `git diff --check` passed; independent read-only review approved the bounded
claims. No live provider, account, model or paid operation ran. This does not cover cancellation,
process containment, unknown-effect parking, UNVERIFIED host handling or the complete P3 crash
matrix. See [MASTER_PLAN section 202](MASTER_PLAN.md#202-m2-p3d-installed-child-death-during-pending-stop-accepted-offline-2026-11-08).

### M2-P3e. Gate recovery on delayed owner-lock availability

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Baseline: `658ba31`. Boundary: extend only the installed-wheel fixed-fake recovery fixture; no
production source changes. After the generation-1 child dies during pending STOP and the first
inspection reports process ABSENT and owner lock AVAILABLE, the fixture acquires a second
parent-owned `LocalOwnerLock`. A public generation-2 START then returns TIMED_OUT with the command
PENDING, reports no spawned child, observes process ABSENT and lock CONTENDED, and leaves the old
STOP PENDING. After the lease is released, the same START recovers generation 2 and the old STOP
becomes UNKNOWN. The FAILED Run has zero Attempts and no invocation, and generation 2 completes
STOP with owner STOPPED and the lock AVAILABLE.

Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
Ruff lint, format and `git diff --check` passed; independent read-only review approved the bounded
claims. The lock is held by a separate parent-owned lease; this does not prove an inherited file
descriptor, process-tree containment, or the remaining crash matrix. No live provider, account,
model or paid operation ran. See [MASTER_PLAN section 203](MASTER_PLAN.md#203-m2-p3e-delayed-owner-lock-recovery-gate-accepted-offline-2026-11-08).

#### M2-P3e1. Retry while an inherited owner-lock descriptor remains open

Source commit: `f0043f3` (`test: cover inherited Product owner lock on retry`). A separate
source-external installed-wheel test starts the fixed-fake owner, confirms its exact process
identity, and SIGSTOPs it before registering the old STOP. After confirming process state `T`, the
test kills the child with STOP still pending. A helper then holds a duplicate of the same open
`runtime-owner.lock` flock description after the parent lease closes. The exact recovery START stays
PENDING with no candidate spawned while the owner process is ABSENT and the lock is CONTENDED; the
old STOP remains PENDING. Releasing and joining the helper allows the identical START to recover
generation 2; the old STOP resolves UNKNOWN, and the new generation stops cleanly with the owner
lock AVAILABLE.

The focused selector passed 1 test with 44 deselected. Scoped Ruff lint/format and
`git diff --check` passed, and independent review reran the selector, including a scheduling-delay
probe after STOP registration. This simulates inherited descriptor retention; it does not prove
Product-created fork behavior, process-tree containment, real systemd behavior or the remaining P3
matrix. No provider, account, credential, model, paid action or host configuration was used. See
[MASTER_PLAN section 317](MASTER_PLAN.md#317-m2-p3e-retry-waits-for-inherited-runtime-owner-lock-descriptor-2026-11-12).

### M2-P3f. Refuse recovery under unknown process observation

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Baseline: `743bb27`. Boundary: extend only the installed-wheel fixed-fake recovery fixture; no
production source changes. After the generation-1 child dies during pending STOP, the fixture
injects a typed UNKNOWN process observation into the parent controller and retries the same
generation-2 START. START returns TIMED_OUT with the command PENDING and no spawned child; the
inspection and process are UNKNOWN, the owner remains generation 1 STOPPING, the owner lock is
AVAILABLE, and the old STOP remains PENDING. The real observer is restored in `finally` before
the fixture continues the P3e parent-held lock gate and successful recovery.

Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
Ruff lint, format and `git diff --check` passed; independent read-only review approved the bounded
claims. The UNKNOWN observation is injected for the parent controller; this does not establish an
actual host observation failure or process containment. No live provider, account, model or paid
operation ran. See [MASTER_PLAN section 204](MASTER_PLAN.md#204-m2-p3f-unknown-process-observation-refusal-accepted-offline-2026-11-08).

### M2-P3g. Refuse recovery under unknown owner-lock observation

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Baseline: `bfc0054`. Boundary: extend only the installed-wheel fixed-fake recovery fixture; no
production source changes. After the generation-1 child dies during pending STOP, the fixture
injects `_observe_lock() == "UNKNOWN"` into the parent controller while the real process
observation remains ABSENT. Retrying the same generation-2 START returns TIMED_OUT with the
command PENDING and no spawned child. The inspection is UNKNOWN, the owner remains generation 1
STOPPING, process remains ABSENT, and the old STOP remains PENDING. The real lock observer is
restored in `finally` before the fixture continues the P3e parent-held lock gate and recovery.

Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
installed_wheel_child_crash_during_stop_preserves_unknown_stop` passed 1 test with 16 deselected.
Ruff lint, format and `git diff --check` passed; independent read-only review approved the bounded
claims. The UNKNOWN lock observation is injected for the parent controller; it does not establish
an actual host lock failure or process containment. No live provider, account, model or paid
operation ran. See [MASTER_PLAN section 205](MASTER_PLAN.md#205-m2-p3g-unknown-owner-lock-observation-refusal-accepted-offline-2026-11-08).

### M2-P3h. Recover installed child failure after ClaimStart

Status: implemented and independently reviewed offline on 2026-11-08; full P3 remains open.
Original baseline: `b73aa73`; hard-exit extension baseline: `8987703`. Boundary: installed-wheel
fixtures for Product startup recovery; no production source changes. The original nested isolated
subprocess imports the installed wheel, calls `start_product_runtime`, and injects a handled
exception at `_apply_ready` after `_apply_claim` succeeds. It records generation 1 as
RECOVERY_REQUIRED, retains the exact first START as UNKNOWN, and releases the owner lock. The
public process controller then starts generation 2 and recovers the old generation.

A second fixture root preserves this handled-exception case and also runs a separate nested
installed-wheel subprocess that exits abruptly with `os._exit(86)` at `_apply_ready`. Immediately
before exit, the child verifies durable generation-1 STARTING state and the exact first START
reference, then bypasses Python exception and cleanup handlers. The parent observes exit 86, the
durable STARTING/PENDING state, an ABSENT process and an AVAILABLE owner lock. A fresh public
controller START recovers and claims generation 2. Both scenarios preserve the parked Task, Run
and workspace facts, with zero Attempts and no invocation.

Evidence: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
claim_before_ready` passed 1 test with 17 deselected; the full module passed 18 tests. Ruff lint,
format, mypy, ASCII and `git diff --check` passed; independent read-only review approved the
bounded claims. The hard exit proves this one ClaimStart-before-READY crash point only. It does not
establish process-tree containment, cancellation or Codex/systemd behavior. No live provider,
account, model or paid operation ran. See [MASTER_PLAN section 206](MASTER_PLAN.md#206-m2-p3h-installed-child-recovers-after-claimstart-before-ready-failure-2026-11-08).

### M2-P3i. Retry after hard exit before ClaimStart

Status: implemented and independently approved offline. Extend the installed-wheel fixed-fake
fixture with a third isolated state root. After START registration and startup preparation, hard
exit the bootstrap subprocess immediately before `_apply_claim`. Verify generation remains 0 with
no owner or bound START reference, the same START remains PENDING, and the owner lock is AVAILABLE.
Then use the public process controller to retry the exact same command ID and reach generation 1
RUNNING. Confirm the parked Task, Run and workspace facts remain unchanged, with zero Attempts and
no provider invocation, then STOP the generation to STOPPED.

This is a fixed-fake pre-ClaimStart crash point only. It does not establish Codex process-scope,
systemd, process-tree containment, cancellation or full P3 acceptance. The fixture has no
provider-runtime settings and does not test V2 recovery-capsule retention. Verification:
`uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
claim_failures` passed 1 test with 17 deselected, including external-wheel build/install and the
existing handled and post-ClaimStart hard-exit cases. Independent review approved the diff and
durable assertions; its own rerun could not complete in its restricted environment. See
[MASTER_PLAN section 209](MASTER_PLAN.md#209-m2-p3i-hard-exit-before-claimstart-and-same-command-retry-implemented-offline-2026-11-08).

### M2-P3j. Recover parent death after START intent and before child spawn

Status: implemented and independently reviewed offline. The sandboxed 2026-11-09 recheck timed
out after 120 seconds in the broader installed smoke; the same timeout reproduced on unchanged
`develop`. At timeout, the first START remained PENDING at generation 0 with no owner. Diagnostic
tracing located the timeout in `ProductRunner.submit` while awaiting the threaded
`SQLiteConfigurationStore.get_snapshot` call. The worker completed its read, but the awaiting
coroutine did not resume; a direct synchronous read succeeds. Outside the sandbox, the focused
smoke passed 1 test and the full touched module passed 18 tests on 2026-11-09. The cause of the
sandboxed timeout is not established, and that run is not acceptance evidence. The installed-wheel
fixed-fake fixture has a fourth isolated state root. In a subprocess using the
installed wheel, the test calls the public process controller for the pending START and injects a
hard exit at its launch boundary, after a fresh inspection verifies the exact command is PENDING,
generation remains 0, there is no owner or process, and the owner lock is AVAILABLE. Emit a marker
at that boundary before `os._exit` to show the child spawn function was not called.

The parent then verifies that the same START remains PENDING with no generation claim and retries
that same command through the public controller. It must reach generation 1 RUNNING and STOPPED
without changing Task, Run or workspace facts or creating Attempts/provider invocations. This is
fixed-fake installed-wheel evidence for the after-intent/before-spawn point only. It does not prove
process-scope creation, process-tree containment, cancellation or full P3 acceptance.

Verification: `uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py
-k claim_failures` passed 1 test with 17 deselected; the full touched module passed 18 tests. The
test builds and installs the locked wheel in an external Python 3.13.12 environment. Independent
review approved the source and assertions. The sandboxed 2026-11-09 recheck timed out and its
diagnostic is not acceptance evidence. See [MASTER_PLAN section 210](MASTER_PLAN.md#210-m2-p3j-parent-crash-after-start-intent-before-child-spawn-implemented-offline-2026-11-08).

#### M2-P3j1. Retry process-bound START after parent death before spawn

Status: implemented and independently reviewed offline. A separate installed-wheel test selects
`CODEX_PROCESS_BOUND_V1` over a disposable fake AppServer and profile. It injects `os._exit` at the
process controller launch boundary after the exact START and its immutable launch/provider basis
are durably registered, but before `Popen`. The parent verifies the exact command remains PENDING,
generation 0 has no owner or process, the owner lock is available, and neither the process-use
directory nor Task, Run and Invocation stores changed. The identical command is retried within its
original deadline; bounded polling observes one launch attempt and the same candidate PID remains
live while the command resolves. Generation 1 reaches RUNNING, and its `RecoveryCapsuleV2`, captured
during successful child startup, is validated before a clean STOP.

Verification: the source-external Python 3.13.12 installed-wheel selector
`uv run --locked pytest -q tests/unit/test_product_process_controller_recovery.py -k
process_bound_before_spawn` passed 1 test with 45 deselected. Scoped Ruff lint/format and
`git diff --check` passed. Independent review reran the selector and approved the final assertions.
This adds process-bound pre-spawn retry evidence only. It does not prove the host systemd/cgroup
launch path, process-tree containment, cancellation, the full P3 matrix, or M2 acceptance. No live
Codex, model, account, credential or paid operation was used. See [MASTER_PLAN section 318](MASTER_PLAN.md#318-m2-p3j1-process-bound-retry-after-pre-spawn-parent-crash-2026-11-12).

### M2-P3k. Recover parent death before START intent registration

Status: implemented and independently reviewed offline. The installed-wheel fixed-fake fixture has a
fifth isolated root with a valid Product resource set and available owner lock. A nested public
controller call replaces `_register` with a hard-exit seam. Before exiting, the seam verifies that
the exact command is absent, the generation remains 0 with no owner or START/STOP binding, and the
owner lock can be acquired. The parent repeats those durable checks, then retries the exact command
through the installed public controller. The retry records the same request with its intentional
`FIXED_FAKE_V1` execution-basis binding and reaches generation 1 RUNNING.

This case creates no Task or Run. Its disposable child is force-killed in the retry subprocess
after the RUNNING assertions, so the case does not establish STOP/drain, Task preservation, Codex
process scope, process-tree containment, cancellation or full P3 acceptance. Verification on
2026-11-09: the focused `claim_failures` smoke passed 1 test with 17 deselected and the full
`test_product_process_controller_recovery.py` module passed 18 tests, both outside the sandbox.
Ruff lint/format and `git diff --check` passed after the final test adjustments. Independent
read-only review approved the test scope and assertions. See [MASTER_PLAN section 211](MASTER_PLAN.md#211-m2-p3k-parent-crash-before-start-intent-and-same-command-retry-implemented-offline-2026-11-09).

### M2-P3. Accept installed process recovery and STOP/drain

Depends on: P2. Boundary: installed-child integration fixtures/tests and a dated evidence report.
Result: wheel-installed fixed child completes the full recovery/claim sequence using a fake
app-server, with real disposable OS process containment where the supported host permits it.
The bounded fixed-fake Task-closure STOP/drain probe in P3c, child-death-during-pending-STOP probe
in P3d, delayed owner-lock gate in P3e, injected process-observation gate in P3f, injected
owner-lock-observation gate in P3g, installed ClaimStart-before-READY recovery in P3h,
pre-ClaimStart same-command retry in P3i, after-intent/before-spawn recovery in P3j,
process-bound pre-spawn retry in P3j1, and before-intent same-command retry in P3k are partial
evidence; they do not satisfy the full crash,
refusal, cancellation, or process-containment requirements below. A separate T1 installed-wheel
offline test now holds a fake Codex turn until active Task cancellation sends `turn/interrupt`, then
verifies journal-derived cancellation and owner STOP. This is one cancellation scenario, not the P3
failure matrix, real systemd containment, or host recovery acceptance; see
[MASTER_PLAN section 265](MASTER_PLAN.md#265-m2-t1-active-owner-cancellation-interrupts-installed-fake-codex-turn-offline-2026-11-10).
Accept crash points before intent commit; after intent and before spawn across the supported launch
path (P3j/P3k fixed-fake and P3j1 process-bound tests are partial evidence); after scope creation
before acknowledgement; after observation; at turn-start; during exact stop; during proof append,
including a durable append whose acknowledgement is lost; during Task-page scan; and before/after
fresh ClaimStart. Cover delayed inherited locks, STOP/cancellation drain and restart after a partial
proof. Unknown units remain untouched; unknown effects park the Task; globally uncertain process
evidence blocks the generation. Check exact durable facts, not just exit codes. Unsupported host
facilities produce UNVERIFIED, not a containment claim.

The host-independent recovery-helper suite covers a durable `PROVEN_EMPTY` append whose
acknowledgement is lost, followed by recovery re-entry with fresh observations and no duplicate
proof. An installed-wheel `CODEX_PROCESS_BOUND_V1` owner test now also commits one proof, loses its
acknowledgement, and retries the exact pending START through generation 3 before a successful STOP.
The existing acknowledgement cases occur after the SQLite commit returns. A new installed-wheel
`txn_exit` mode instead exits after the actual `PROVEN_EMPTY` insert and validated reread while the
SQLite transaction remains open, before commit. Parent readback confirms rollback to the two
`OBSERVED`-only records; retrying the exact START appends one proof per use, preserves Task/Run/
Invocation facts, reaches generation 3, and STOPs cleanly. This closes the transaction-interior
process-death point only; it does not simulate power loss or establish actual systemd/cgroup
behavior. Full P3 acceptance remains open. See
[MASTER_PLAN section 258](MASTER_PLAN.md#258-m2-p3-lost-acknowledgement-proof-append-retry-tested-offline-2026-11-10)
and [section 298](MASTER_PLAN.md#298-m2-p3-installed-owner-retries-lost-proof-ack-2026-11-11),
[section 310](MASTER_PLAN.md#310-m2-p3-proof-append-transaction-interior-crash-recovered-offline-2026-11-11).

The installed-wheel exact-stop recovery test also kills the owner after the fake Task unit is live,
with its exact launch intent retained but before the `OBSERVED` event append. It verifies the intent
matches the unit name, process-use ID, PID, start ticks and capsule digest, with no unknown unit in
the fake inventory. Recovery stops that exact unit and appends `INTENT_TO_PROVEN_EMPTY`. A second
child exit after generation 2 becomes `FAILED` and `recovery_only` leaves the same START pending;
retry completes generation 3 without duplicate stop/proof or further Task/Run/invocation mutation.
Recovery retains the interrupted Attempt as `FAILED` with its invocation identity and plan. The two
focused installed-wheel selectors passed, and independent review reran both (2 passed); scoped Ruff
lint/format and `git diff --check` passed. This is offline fake evidence, not actual systemd/cgroup or
live-provider behavior. Full P3 remains open. See
[MASTER_PLAN section 311](MASTER_PLAN.md#311-m2-p3-recovers-live-unit-with-intent-only-process-use-record-2026-11-11).

An installed-wheel fake AppServer test now covers owner death after the AppServer durably receives
`turn/start` and withholds its reply. The fixture orders the Task process-use identity before the
quota observation identity because the fake subtree observer sees the shared profile tree; the test
verifies that journal order. Recovery stops and proves both exact process-use units empty before the
original Attempt is reconciled as `FAILED` with `UNKNOWN` effects. The original Invocation stays
`DISPATCHED` without a receipt, the Task remains open and unreviewed, and generation 2 starts and
stops cleanly. The focused source-external Python 3.13.12 installed-wheel selector passed, and an
independent review reran it successfully. Scoped Ruff lint/format and `git diff --check` passed. This
is offline fake evidence; it does not establish real-provider behavior or systemd/cgroup containment.
Full P3 remains open. See [MASTER_PLAN section
312](MASTER_PLAN.md#312-m2-p3-installed-recovery-after-turnstart-acknowledgement-loss-2026-11-11).

A follow-on installed-wheel experiment attempted the adjacent `thread/start` acknowledgement-loss
point but stopped before owner termination when it found the Invocation in `PLANNED`. It did not
test recovery and remains historical, unaccepted evidence; see [MASTER_PLAN section
313](MASTER_PLAN.md#313-m2-p3-thread-start-experiment-left-unaccepted-2026-11-11). A separate
completed test now exercises the full boundary. The fake AppServer persists `thread/start` before
withholding its response; before owner death, the Attempt is PENDING, the Invocation is PLANNED and
no `turn/start` was received by that first-generation fake process. Same-command recovery proves
both exact process-use records empty. The original Invocation becomes RECEIVED with the runner's
synthetic `NOT_STARTED` result, while its Attempt is FAILED with no start time or reconciliation.
The Task remains RUNNING without Review or closure, and generation 2 stops cleanly. This classifies
the Task-turn boundary only: the fake proves request receipt, not real provider session creation,
session cleanup or billing. The source-external Python 3.13.12 installed-wheel pair passed 2 tests
with 42 deselected; scoped Ruff/format and diff checks passed. Independent review and the current
evidence are recorded in [MASTER_PLAN section
314](MASTER_PLAN.md#314-m2-p3-installed-threadstart-acknowledgement-loss-recovery-2026-11-12).

Partial current-host scope evidence: all 11 `requires_user_manager` tests in
`tests/unit/test_codex_scope_launch.py` passed across three explicit locked-uv runs using the fake
AppServer or small helper processes. The checks cover exact child environment, inherited profile
lock lifetime, empty-scope cleanup, escaped descendants and nested cgroup cleanup, unknown/duplicate
unit refusal, and crash-held lock release. This verifies the existing Codex scope-launch layer on
the current host, not installed-wheel Product owner composition using real scopes. The complete P3
matrix and owner STOP/cancellation/restart integration remain open. See
[MASTER_PLAN section 226](MASTER_PLAN.md#226-m2-codex-systemd-scope-integration-evidence-2026-11-09).

The direct ProductRunner/Codex adapter integration module also passed 7 tests with the fake
AppServer and actual disposable systemd user scopes. It covers quota and thread exchange, Task
artifacts and review closure, same-profile continuation, generation handoff, and refusal paths.
This is direct ProductRunner evidence, not the installed-wheel Product owner recovery/STOP path or
real Codex execution. See [MASTER_PLAN section 229](MASTER_PLAN.md#229-m2-productrunner-fake-appserver-path-passed-with-real-scopes-2026-11-09).

P3 design accepted offline on 2026-11-09: keep the complete fake-port composition separate from a
second exact test-only composition that uses real systemd process-use launch, observation, cleanup
and recovery with a digest-pinned fake AppServer. The systemd test mode uses its own persisted
`RuntimeExecutionBasis` so a restart cannot reinterpret fake process evidence as host observations.
The bounded implementation adds the private composition and child entrypoint, exact basis checks in
registration/startup/recovery/owner operation, and a host-gated installed-wheel test for fake Task
scope observation, STOP empty proof and same-mode clean restart. The installed-wheel test skipped
because this sandbox has no reachable systemd user manager. It does not prove host manager/cgroup
behavior or close P3 recovery, crash/refusal, cancellation or process-containment acceptance. The
SQLite Product CLAIM_START reducer now accepts the distinct systemd-test basis while enforcing
equality with the pending command and requiring the capsule digest; shared ClaimStart and
RecoverAbandoned validators enforce the same digest requirement. Offline registration/claim/ready/
reopen and missing-digest refusal tests passed for this basis; a reducer-only probe also confirmed
its digest guard when contract validation is bypassed. Existing FIXED_FAKE_V1 and
CODEX_PROCESS_BOUND_V1 tests still pass. The installed-wheel host fixture was corrected to use
private copies of the local systemd tools and the actual user-manager and cgroup roots. Since
Python 3.13.12 does not expose `os.pidfd_open`, the manager anchor now uses the libc wrapper with
bounded PID input, explicit ctypes signatures and errno mapping. The focused manager-context suite
passes 42 tests. An attempted installed-wheel fake-owner smoke entered `RECOVERY_REQUIRED` during
child START bootstrap after `PermissionError` opening the system manager's cgroup namespace, before
any provider invocation. Read-only checks also confirmed that cgroup and mount namespace descriptors
are inaccessible in this execution environment. The host gate now checks those prerequisites and
skips the smoke here; this is not host owner Task, STOP, restart or containment evidence. Full P3
recovery, crash/refusal, cancellation and process containment acceptance remain open. See [MASTER_PLAN
section 240](MASTER_PLAN.md#240-m2-p3-libc-pidfd-fallback-and-manager-context-host-gate-2026-11-09). The design
and implementation evidence are in [sections 231-232](MASTER_PLAN.md#231-m2-p3-systemd-backed-fake-owner-test-composition-design-accepted-offline-2026-11-09)
and the [accepted P3 test-composition design](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-design-m2-p3-systemd-backed-fake-owner-test-composition).

Host-gated installed-wheel fake-owner evidence on 2026-11-28: commit `aca6f91` added an active-turn cancellation variant while retaining normal completion. Both variants ran through actual disposable user-systemd scopes with the fixed fake AppServer (2 passed, 57 deselected; no skips). Cancellation after fake `turn/start` sends `turn/interrupt`, settles Task/Run/Step/Attempt as CANCELLED, retains an invocation receipt with `process_terminated=true`, confirms the exact Task unit is gone, and leaves no `codex-*` units after STOP. Scoped Ruff, format, mypy and diff checks passed. This is offline fake-provider evidence only; real-provider cancellation and timeout, the full P3 recovery/crash/refusal matrix, and M2 acceptance remain open. See [MASTER_PLAN section 409](MASTER_PLAN.md#409-host-gated-installed-wheel-fake-owner-cancels-active-turn-through-real-systemd-scopes-2026-11-28).

Offline partial evidence on 2026-11-11: an installed-wheel test stages an abandoned generation in
`RECOVERY_REQUIRED`, then starts a fixed-fake recovery child with a test-only wrapper. It injects
`SQLiteTaskStore.list_project_tasks` failures on the first and second calls. The second-page case
has both empty-history and populated-history variants; each first reads all 128 rows from page one
and receives a non-null cursor before the injected failure. The populated variant contains a
settled fake Attempt and Invocation, and confirms they remain unchanged. It does not prove recovery
reads that settled Invocation: `ProductRunner` returns READY without invocation lookup for a Task
with no open Attempts. All cases preserve the isolated installed interpreter, exact launch
arguments, and controller `env={}`. Failed recovery leaves START PENDING, owner
`RECOVERY_REQUIRED`, process ABSENT and owner lock AVAILABLE, with byte-identical
Task/Execution/Invocation databases. The focused cases pass. Failure after partial recovery proof
remains a separate gap. See [MASTER_PLAN section 297](MASTER_PLAN.md#297-m2-p3-task-page-failure-preserves-populated-history-2026-11-11).

Additional offline partial evidence on 2026-11-11 covers failed exact-unit stopping and retry. An
installed-wheel fake-owner test starts with a SIGSTOPed exact TaskAttempt PID/start-time identity.
The first recovery START injects one exception before the exact stopper delegates, leaving the same
process live, generation 2 `RECOVERY_REQUIRED`, the same START PENDING, the owner lock AVAILABLE,
Task/Run/invocation unchanged, and process-use records `OBSERVED`-only. Retrying the same START reuses
the marker-bound process-use/unit identity, resumes and normally stops that exact process, records
exactly one `PROVEN_EMPTY` per process use, reaches generation 3, then cleanly STOPs and releases the
lock. The focused selector passed 1 test (32 deselected) in 23.69 seconds; independent critic rerun
passed 1 test in 23.83 seconds. Ruff lint/format and `git diff --check` passed. This is offline fake
evidence only, not real systemd/cgroup or live-provider evidence; full P3 remains open. See
[MASTER_PLAN section 299](MASTER_PLAN.md#299-m2-p3-installed-owner-retries-failed-exact-unit-stop-2026-11-11).

The installed-wheel lost-proof-ack test now also covers abrupt recovery-child exit after the SQLite
append returns and before the recovery coordinator receives the acknowledgement. Exit mode writes an
external marker and uses `os._exit(73)`. The same START remains PENDING with generation 2
`RECOVERY_REQUIRED`, process ABSENT and owner lock AVAILABLE. Readback shows exactly one committed
proof and one `OBSERVED`-only record; retry reaches generation 3 with exactly one proof per record,
then STOPs cleanly. Both the existing exception mode and abrupt-exit mode passed, as did the
independent critic run (2 cases). The crash occurs after the completed append, not inside an open
SQLite transaction; it remains offline fake evidence without real systemd/cgroup or provider
behavior. Full P3 remains open. See [MASTER_PLAN section 300](MASTER_PLAN.md#300-m2-p3-installed-owner-recovers-after-proof-commit-child-exit-2026-11-11).

A third parameterized mode exits the recovery child with code 72 after the coordinator constructs a
`PROVEN_EMPTY` event and enters the append wrapper, but before the real SQLite append is called. The
same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, process ABSENT, owner lock
AVAILABLE, and both process-use records `OBSERVED`-only. Retrying the exact START writes exactly one
proof per record, reaches generation 3, and STOPs cleanly. The focused selector passed 3 cases; the
independent critic passed the new pre-append case and reused its accepted result for the unchanged
exception and post-commit exit modes. This crash occurs before the append begins, not inside a
SQLite transaction. Evidence remains offline fake only, not real systemd/cgroup or provider
behavior. Full P3 remains open. See [MASTER_PLAN section 301](MASTER_PLAN.md#301-m2-p3-installed-owner-retries-before-proof-append-child-exit-2026-11-11).

The installed-wheel exact-unit stop recovery regression now also covers abrupt child exit after the
exact TaskAttempt stopper returns and the retained PID/start identity is absent, but before the
coordinator receives the acknowledgement. A test-only recovery wrapper exits with code 74 at that
boundary. The same START remains PENDING with generation 2 `RECOVERY_REQUIRED`, process ABSENT,
owner lock AVAILABLE, unchanged Task/Run/invocation facts, and `OBSERVED`-only process-use records.
Retry observes the stopped TaskAttempt without calling the stopper again, appends one
`PROVEN_EMPTY` per record, reaches generation 3, and STOPs cleanly. The test assigns deterministic
process-use ID prefixes so TaskAttempt sorts before quota observation; the fake subtree observer
checks all live units in the profile and would otherwise refuse before reaching this injected stop.
The focused installed-wheel selector passed both exception and exit modes (2 passed in 49.38
seconds); an independent critic also passed the exit mode. Ruff lint/format and `git diff --check`
passed. Evidence is offline fake only, not real systemd/cgroup or provider behavior; full P3 remains
open. See [MASTER_PLAN section 302](MASTER_PLAN.md#302-m2-p3-installed-owner-recovers-after-task-stop-child-exit-2026-11-11).

The installed-wheel lost-proof-ack regression now also covers abrupt recovery-child exit after the
second and final `PROVEN_EMPTY` append returns. The wrapper delegates both appends to
`SQLiteProviderInvocationStore.append_process_use_event`, then writes an external marker and exits
with code 75 before the coordinator receives the final acknowledgement. Both process-use records
are already `OBSERVED, PROVEN_EMPTY`; START remains PENDING with generation 2 `RECOVERY_REQUIRED`,
process ABSENT and owner lock AVAILABLE. Task, Run and Invocation facts are unchanged. Retrying the
same START adds no proofs, reaches generation 3 and STOPs cleanly. The four-mode focused selector
passed (4 passed in 154.10 seconds); the new mode passed again independently before and after review.
Ruff lint/format and `git diff --check` passed. This is offline fake installed-wheel evidence, not
real systemd/cgroup or provider behavior, and does not simulate death inside an open SQLite
transaction. Full P3 remains open. See [MASTER_PLAN section 303](MASTER_PLAN.md#303-m2-p3-installed-owner-recovers-after-final-proof-child-exit-2026-11-11).

The installed-wheel active-Task recovery regression now also exits after exact process-boundary
proof is accepted and immediately before `ProductRunner._write_bundle` persists the original
interrupted Attempt as `UNKNOWN`. A test-only child wrapper matches the exact Task and Attempt,
writes an external marker, then exits with code 76 without calling the original Run write. The fake
fixture has no planned or live actions, so retry can use the protocol's automatic Runner
reconciliation. At the crash point both process-use records are already `OBSERVED, PROVEN_EMPTY`,
while the same START is PENDING, generation 2 is `RECOVERY_REQUIRED`, process is ABSENT, owner lock
is AVAILABLE, and the original Task/Run/Invocation are unchanged. Retrying the same START records
the original Attempt as `FAILED` with `RUNNER` reconciliation, `UNKNOWN` effects, and checkpoint
evidence. Its invocation identity is retained and no proof duplicates appear. The test does not
assert a total Attempt or turn count after recovery. The focused three-mode selector passed (3
passed); the independent critic passed the new mode. Ruff lint/format and `git diff --check` passed.
Evidence is offline fake only; it does not establish live-provider or real systemd/cgroup behavior.
Full P3 remains open. See [MASTER_PLAN section 304](MASTER_PLAN.md#304-m2-p3-installed-owner-recovers-before-unknown-attempt-write-2026-11-11).

The installed-wheel active-Task recovery test now also covers child exit after the original Attempt
has been durably written as `UNKNOWN` but before Step/Task projection. A test-only `_project` wrapper
rereads the exact Run and Attempt, records the `UNKNOWN` outcome outside the Runtime root, and exits
with code 78 before delegating. At the crash point, both process-use histories are already
`OBSERVED, PROVEN_EMPTY`; START remains PENDING with generation 2 `RECOVERY_REQUIRED`, process
ABSENT and owner lock AVAILABLE. Task and Invocation remain unchanged, and the original Attempt is
`UNKNOWN` without reconciliation in Run. Retrying the same START projects and reconciles that same
Attempt as `FAILED` under `RUNNER` authority with `UNKNOWN` effects and checkpoint evidence. It
retains the original invocation identity and adds no proof events. The fixture has no planned or
live actions. It does not assert the total number of later Attempts or turns. The focused four-mode
selector passed (4 passed); the new mode also passed independently and in critic review. Ruff
lint/format and `git diff --check` passed. This is offline fake evidence, not real systemd/cgroup or
live-provider evidence; full P3 remains open. See [MASTER_PLAN section 305](MASTER_PLAN.md#305-m2-p3-installed-owner-recovers-after-unknown-projection-child-exit-2026-11-11).

The installed-wheel active-Task recovery test now covers child exit with code 79 after generation 2
is durably FAILED with `recovery_only=true` and before the pending retry START reaches ClaimStart.
After exit, the same START remains PENDING, generation 2 remains current, the old process is absent,
and the owner lock is available. The two process-use proofs and original Attempt reconciliation are
retained. On retry, child-side instrumentation delegates to the real old-process observation,
process-use journal validation, safe Task/Project continuity scan, and held-lock validation; the
claim gate requires those successful checks in order before real ClaimStart. The same START reaches
generation 3 and STOPs cleanly without duplicate proofs or reconciliation. The focused installed-
wheel selector passed all five modes; the new mode passed independently and in the independent
critic run. Ruff lint/format and `git diff --check` passed. Evidence remains offline fake only, not
live-provider or real systemd/cgroup behavior. Full P3 remains open. See [MASTER_PLAN section
306](MASTER_PLAN.md#306-m2-p3-installed-owner-retries-completed-recovery-before-claim-child-exit-2026-11-11).

Update 2026-11-12: three installed-wheel regressions cover a live unknown inventory unit that is
never observed or stopped and fences recovery, an authorized action with an UNKNOWN outcome that
parks the Task without replay, and a process-bound crash before START registration. The serial
installed-wheel matrix command is now documented in the process-boundary protocol; a clean run on
an idle host is still required. The host cannot open `/proc/<user-manager>/ns/*` unprivileged
(`cap_wake_alarm` on the user manager). The unprivileged manager-root attestation that replaces
the namespace descriptors is implemented and merged into `develop`; an independent review found no
production-code defect. Unreproduced: the reviewer did not repeat the real-host installed-wheel
systemd runs, and a clean idle-host matrix run is not required under the relaxed rules. See
[MASTER_PLAN sections 320](MASTER_PLAN.md#320-m2-p3-host-finding-user-manager-namespaces-are-not-readable-unprivileged-2026-11-12),
[323](MASTER_PLAN.md#323-m2-p3-unknown-unit-unknown-effect-and-process-bound-before-intent-coverage-2026-11-12)
and [324](MASTER_PLAN.md#324-m2-p3-manager-root-attestation-implementation-status-2026-11-12).

Checks: documented serial installed-wheel matrix; no provider account, model or paid operation.

### M2-S1. Close live-admission contracts, enforcement and evidence gaps

Depends on: accepted Developer controls/subscription guard; may proceed alongside P1-P3 with
disjoint docs/policy ownership. Boundary: provider eligibility, Developer admission and secret/auth
reference contracts. Proposed changes need review before implementation; use consecutive contract
and implementation briefs for missing enforcement, not a checklist-only completion.
Result: [M2 live-admission evidence inventory](M2_LIVE_ADMISSION.md) binds the exact CLI, mediated
tools, native-discovery suppression, supported authentication provisioning, secret-storage
mechanism, billing classification and in-turn guard to offline evidence, the dated 2026-11-04 live
record, and explicit gaps. The subscription-only in-turn guard has offline acceptance. This is an
inventory only: it does not close S1 or establish current-path live safety. Paid
credit opt-in/enforcement and any missing secret/reference boundary remain open; prove refusal paths
offline before S2. Never infer billing support from quota availability or an account label.
Unknown/metered billing stays denied.
Accept: no native tool, approval path or subprocess bypasses mediation; changed/revoked rights
invalidate permission; logs/artifacts exclude secrets. The inventory records offline controls but
keeps current-path live controls, auth/secret provisioning, and live billing/in-turn assurance open.
Paid use remains prohibited. The owner decision of 2026-11-30 authorizes M2-scope live checks within
ordinary subscription quota and current Product limits; resolve technical choices from source and
supported evidence. A 2026-11-09 check of the official Codex authentication docs
confirms the documented `file` store under `CODEX_HOME` and that `codex login status` reports the
active authentication method, but does not establish remote session validity or billing. See the
[live-admission inventory](M2_LIVE_ADMISSION.md#evidence-matrix) and [credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md#current-upstream-documentation-check).

#### M2-S1a. Check Codex auth-file metadata at launch preflight

Status: independently reviewed and accepted offline for S1a on 2026-11-08.
The profile-home check opens an
existing `auth.json` without following symlinks or reading contents, then requires a regular file
owned by the Harness user with owner-read permission, no group/other or execute access, no special
mode bits, and one link. Its metadata identity is pinned in `CodexLaunchSpec` and rechecked under
the profile lock immediately before adapter or quota process startup. Replacement, unsafe mode,
wrong type, foreign owner, hardlink, or absence-to-present change refuses before process spawn.
`None` records absence only; this slice does not define credential eligibility or allow missing,
present-unverified, or quarantined profiles to run Tasks or quota. It does not authenticate, read
credential bytes, provision credentials, or prevent a same-user change after the last preflight.

Evidence: the profile-home suite passed 75 tests, the Codex adapter suite 183 tests, and the Codex
quota suite 114 tests (372 total). Full repository mypy passed on 269 source files; full Ruff,
format and diff checks passed. Independent review reran all 75 profile-home tests and refused
root, profile and Codex directory replacement probes with auth both present and absent. The slice
remains separate from S1 acceptance, live authentication and authorization. See [MASTER_PLAN
section 187](MASTER_PLAN.md#187-m2-s1a-codex-auth-file-metadata-preflight-accepted-offline-2026-11-08).

#### M2-S1b. Refuse unsupported Codex credential references

Status: accepted offline. Boundary:
`providers/codex/runner.py`, `providers/codex/adapter.py`,
`core/product_runner_select.py`, ProductRuntime Codex composition, and focused tests.
The Codex Task adapter factory compares the pinned AccountProfile with the current
Harness catalog profile and refuses a changed profile or any non-null
`credential_ref`. The adapter itself refuses a pinned non-null reference before
launch. Quota composition checks the current catalog profile before invoking the
quota observer and fails closed if the lookup is absent, invalid, belongs to a
different profile/provider, or has a non-null reference. It does not compare the
complete current profile with the Task-pinned profile. ProductRunner selection skips pinned profiles with a
non-null reference before quota observation. The gate resolves no credentials and
does not alter `auth.json`.

Verification on 2026-11-09: all Codex runner and ProductRunner tests passed (98
tests), the two selected Codex adapter refusal checks passed, and the ProductRuntime
composition wiring check passed. Repository-wide Ruff check and format passed;
scoped mypy passed on all eight changed Python files. Repository-wide mypy reported
32 errors in unchanged `tests/unit/test_product_generation_active_recovery.py`;
that file is outside this change. `git diff --check` and ASCII checks passed. A
separate 12-test integration command also ran five tests guarded by the real systemd
user-manager availability probe; all 12 passed. This exceeded the intended offline
test boundary and is not repeated. Independent security review passed for this refusal scope.
This does not implement credential provisioning, authentication eligibility,
revocation, live admission, or S1 acceptance. See [MASTER_PLAN section
224](MASTER_PLAN.md#224-m2-s1b-refuse-unsupported-codex-credential-references-offline-2026-11-09).

An independently reviewed follow-on also requires ProductRunner's current full catalog profile to
equal the Task-pinned profile before selection, after the asynchronous restriction check, and after
quota observation plus the final restriction check. Missing, invalid, changed, or unreadable catalog
profiles fail closed. This closes the observed profile-drift window at these selection boundaries;
it does not make catalog check/use atomic or replace the Codex adapter factory's own full-profile
comparison. See [MASTER_PLAN section 225](MASTER_PLAN.md#225-m2-s1-profile-drift-refused-during-selection-offline-2026-11-09).

The profile-drift follow-on adds four focused regressions. The selector and pinned-reference subset
passed 5 tests; Ruff check/format, scoped mypy, and diff checks passed. Independent read-only review
approved the source and tests, accepting the lead's recorded test evidence after its own sandboxed
pytest attempt stalled. This remains a narrow offline selection guard and does not close S1 or live
admission.

#### M2-S1c. Gate Codex use on credential eligibility

Status: merged into develop; independently reviewed (Opus, ACCEPT WITH FIXES, the one major
state-machine fix applied). Durable per-profile eligibility states and a Task/quota preflight gate
refuse every non-ELIGIBLE or changed-identity case before spawn.
Update 2026-11-24 ([section 329](MASTER_PLAN.md#329-m2-s1c-codex-profile-commands-owner-spawn-gate-and-account-check-2026-11-24)):
`codex-profile observe|verify` operator commands with a real non-turn verifier, the same gate on the
owner process-use spawn path, and a catalog account-hash check at selection and launch exist, tested
offline only. Further update 2026-11-24 ([section 334](MASTER_PLAN.md#334-m2-s1c-own-token-refresh-keeps-eligible-2026-11-24)):
a token refresh made by the Harness's own child under the held profile lock keeps the profile
ELIGIBLE; foreign changes still quarantine. `verify` has not been run live. Live admission remains open. See [MASTER_PLAN section
325](MASTER_PLAN.md#325-m2-s1c-codex-credential-eligibility-gate-merged-2026-11-12).
Update 2026-11-24 ([section 341](MASTER_PLAN.md#341-m2-s1c-offline-credential-boundary-regressions-2026-11-24)):
offline regressions prove the owner quota eligibility gate and both Task/quota launch-identity
confirmations refuse before provider spawn or quota use. Live admission remains open.

### M2-S2. Obtain bounded current-path live evidence

Depends on: S1 and P3 for process/restart claims. Boundary: explicit feasibility report and opt-in
checks against the supported binary and Harness-owned profiles, not default tests.
Before execution, record the user's authorized actions/model-turn allowance, accounts, cost
classification, limits and stop conditions. The previous ten-turn allowance is exhausted.
Current-host follow-up on 2026-11-09: the PATH-resolved CLI and an explicit release-directory
candidate reported different releases under isolated `--version`; no App Server handshake was run.
The version pin was later removed (MASTER_PLAN section 368): the observed `initialize.userAgent`
version is recorded. On 2026-11-30 the owner authorized M2-scope live checks within ordinary
subscription quota and current Product limits; paid use is prohibited. Follow [the current live
boundary](M2_LIVE_ADMISSION.md#current-boundary), and limit each check to a named M2 criterion.
Result: verify missing current-path isolation, effective sandbox/mediation, cancellation, account
billing/guard and provider error-signal claims. Use fixtures for destructive/exhaustion scenarios;
never burn quota or credits merely to force a signal. Mark unobserved live behavior UNVERIFIED and
keep the relevant capability closed. An unsupported boundary is a blocker to resolve, not a reason
to weaken the specification. No Role calibration Tasks or pre-activation behavior trials.
Accept: evidence names baseline, binary/protocol, action, observation and limitation; independent
review decides eligibility. This card does not activate Developer or broaden beyond the owner
authorization in [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md#current-boundary).
A 2026-11-30 non-turn verification of `codex-work` returned ELIGIBLE,
SUBSCRIPTION_INCLUDED and a fresh AVAILABLE observation (section 415). It provides no Task,
model-turn, cancellation, or process-containment evidence.

### M2-R1. Integrate automatic continuation, wait and profile switch

Status 2026-11-27: R1-lite is in current `ProductRunner` (`e17149c`, [MASTER_PLAN section 331](MASTER_PLAN.md#331-m2-r1-lite-quota-failover-inside-productrunner-v2-lite-storage-protocol-superseded-2026-11-24)). `ProductRunner._quota_exclusions` keeps a QUOTA-failed profile out until its due time, `_observation_failed` records the observation-retry for a RUNNING Task, and `_observation_backoff` returns before another Attempt while that retry is in the future. `test_quota_failed_profile_is_not_redispatched_after_a_running_observation_failure` covers the later visit. The section 271 RUNNING observation gap is closed offline. It does not accept R1, live profile switching, or M2. The v2-lite storage slices stay superseded.

Historical notes, not a current gap: The SQLite ExecutionStore now preserves ordered Step/Attempt
prefixes and lifecycle facts across successive revisions, but its initial receipt is unconstrained
and it does not verify settled invocation evidence or authenticate a historical baseline. A simple
tail-based guard still cannot establish the latest retained failure or retry authority. See
[MASTER_PLAN section 291](MASTER_PLAN.md#291-m2-r1-attempt-history-authority-gap-2026-11-11) and
[MASTER_PLAN section 292](MASTER_PLAN.md#292-m2-executionstore-step-and-attempt-history-guard-2026-11-11).
The bounded history consistency guard and its legacy-read impact are recorded in
[Execution Storage](EXECUTION_STORAGE.md). Section 271 recorded the RUNNING observation gap; section 331 and the symbols above close it.
The bounded [protocol direction](M2_RUNNING_QUOTA_OBSERVATION_PROTOCOL.md) passed independent review;
the [Attempt account-binding design](M2_ATTEMPT_ACCOUNT_BINDING_PROTOCOL.md) also passed independent
review. A bounded [Attempt history authority direction](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md)
passed independent design review on 2026-11-11. It defines canonical Product genesis, bounded
current-head/exact-revision reads, exact settled receipt linkage, and a separate explicit
reconciliation basis. It grants no runtime authority. The v2 maintenance fence, durable migration baseline, and provider enforcement were not built. Section 331 removed them as a precondition for R1.
The pure standalone account-binding model is independently reviewed; it is not wired to selection,
history or provider dispatch. See [MASTER_PLAN section 274](MASTER_PLAN.md#274-m2-r1-standalone-attempt-account-binding-model-2026-11-10).
The model now has a separately reviewed pure validator for exact Run, Attempt and snapshot context;
capture and persistence were not added. Section 331 accepts that loss and does not call for a storage migration. See [MASTER_PLAN section 277](MASTER_PLAN.md#277-m2-r1-attempt-account-binding-context-validation-2026-11-10).
The [ExecutionStore v2 migration direction](M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md) is reviewed.
Its maintenance fence, baseline, and implementation were not built, and section 331 superseded that migration.
The [maintenance authority direction](M2_MAINTENANCE_AUTHORITY_PROTOCOL.md) passed independent
review. Its authority, cross-process admission, and OS enforcement were not built; section 331 does not make them the next slice.
The existing ExecutionStore v1 writer now rechecks format identity and metadata after acquiring its
write transaction; this bounded race fix does not implement migration or global maintenance. See
[MASTER_PLAN section 276](MASTER_PLAN.md#276-m2-executionstore-post-lock-format-check-2026-11-10).

An installed-wheel fake-owner regression verifies that two configured profile IDs with the same
account hash do not create a second dispatch after the first profile reports quota exhaustion.
It retains the distinct-account switch case. See [MASTER_PLAN section 270](MASTER_PLAN.md#270-m2-r1-shared-account-quota-refusal-tested-offline-2026-11-10).

An installed-wheel fake-owner test now also covers owner death during `WAITING_FOR_QUOTA`, recovery
to the next generation, and a fresh available observation before the one successful dispatch. The
same-generation case remains covered. See [MASTER_PLAN section 269](MASTER_PLAN.md#269-m2-r1-quota-wait-owner-recovery-tested-offline-2026-11-10). This does not close R1, P3, or live admission.

Update 2026-11-12, corrected 2026-11-27: the [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md)
was accepted in [MASTER_PLAN section 322](MASTER_PLAN.md#322-m2-r1-executionstore-v2-lite-protocol-accepted-2026-11-12), then superseded by R1-lite in section 331. Slices a-e are not required and are not implemented. There is no new ExecutionStore version.

Depends on: P3; offline fake-server work can precede S2. Boundary: ProductRunner selection/waits,
owner scheduler/generation and their existing tests.
Result: one normal owner-driven path resumes after a safe checkpoint, visits due quota waits,
and switches to a distinct eligible account bucket. Later Attempts use fresh `thread/start`, pinned
instructions, bounded actual diff/commits and prior final message; native resume stays unsupported.
Accept: crash/restart, lost wait index, unknown/stale/error observation, reset hint without fresh
availability, duplicate bucket, revoked Role/profile, changed settings and cancellation cannot
cause blind replay, duplicate dispatch, paid fallback or repeated uncontrolled retries. Unknown
external effects remain parked. Cover both configured accounts and no-eligible-profile behavior.
Checks: whole-owner fake-server recovery/wait/switch matrix plus focused scheduler tests and review.

Offline evidence on 2026-11-08: a new ProductRunner regression covers unreadable and missing wait
records. A missing record is due immediately, but the locked visit performs a fresh quota
observation; when the profile remains EXHAUSTED, the Task receives a new wait record without an
Attempt or provider dispatch, and it is not immediately rediscovered. The affected recovery, runner,
and Runtime scheduler suites passed 183 tests; the fake-server Codex/ProductRunner suite passed 7.
This closes only the missing-index recovery case;
integrated owner-driven Codex resume and profile switching remain open.

Installed-wheel owner evidence on 2026-11-28: the due-wait selector disables the only Codex profile,
revokes its Role, or changes the profile revision away from the Task's pinned snapshot while the
Task is WAITING_FOR_QUOTA. When the wait becomes due, the owner refreshes the wait without adding a
process-use record or Attempt, then drains STOP. A separate case deletes the wait index and confirms
the owner performs a fresh available-quota observation before dispatching one Attempt. Another case
returns a quota-read error, records a durable future retry, and leaves the Task waiting without an
Attempt or invocation. An UNKNOWN response also records a durable future retry without an Attempt.
When a due wait carries a future reset hint, the owner still performs a fresh observation; if it
remains exhausted, the owner replaces the hint with a new wait. The cancellation case queues the
exact request while holding the Task lock as the wait becomes due; the owner closes the Task and Run
without new Step, Attempt, invocation or process-use records, removes the wait, and drains STOP. The
source-external selector passed the cancellation case (1 passed, 57 deselected); scoped Ruff, format,
mypy and diff checks passed. These cases do not establish live restriction enforcement or close the
other R1 recovery cases. The stale-data case here is the future reset hint: the quota contract
defines no age threshold for observed_at, and this does not prove an old response timestamp is rejected.

Offline accepted on 2026-11-08 after independent review: a separate atomic
Project/Task-scoped quota-observation retry record stores failed time, positive failure count and
next retry time using the bounded quota back-off policy. Discovery and locked due-visit honor a
future retry even when the normal quota-wait record is missing or expired. At retry time a fresh
observation remains required before any dispatch; observer failure does not create or overwrite a
confirmed quota wait. Successful exhausted observations restore the normal wait and remove the
retry record. Retry storage is included in existing-only Product Runtime directory validation and
the fixed generation resource digest. Focused evidence covers missing and expired wait records,
restart persistence, repeated pre-retry discovery, back-off and scope, exhausted restoration,
Task exit, and Runtime directory identity.

Verification: the focused ProductRunner and Runtime resource/scheduler suites passed 360 tests;
three post-suite targeted regressions also passed. Locked Ruff lint/format, mypy for src/tests,
diff, ASCII and local Markdown-link checks passed. The full repository pytest suite was not run.
No live provider, process, model turn, account or paid operation was used. This closes only the
observation-retry loop; integrated owner-driven Codex resume/profile switch and M2 exit remain
open. See the [quota-wait reconciliation protocol](QUOTA_WAIT_RECONCILIATION_PROTOCOL.md).

Offline evidence on 2026-11-10: a source-external installed-wheel Product owner regression starts a
Task with two distinct fake Codex account buckets. The first profile reports `usageLimitExceeded`
after writing a safe checkpoint in the Task workspace. A later Attempt uses a fresh thread on the
second profile, includes the bounded workspace diff and prior final message, writes the result, and
reaches `WAITING_FOR_APPROVAL`; the owner then completes STOP with exit code 0 and releases its
lock. The private wrapper takes its workspace from the exact `thread/start` request and its fixed
profile-switch mode is admitted only by the offline composition allowlist. The offline composition
suite passed 11 tests, Ruff lint/format passed, and the installed-wheel owner test passed 1. This is
one successful quota-driven account switch only. It does not close due-wait/restart/revocation and
failure-path cases, P3 containment, R1, or M2. No live Codex, account, model, paid action, or external
write was used. See [MASTER_PLAN section 266](MASTER_PLAN.md#266-m2-r1-installed-wheel-fake-owner-quota-profile-switch-offline-2026-11-10).


Offline evidence on 2026-11-10: a separate source-external installed-wheel Product owner test starts
with one Codex account whose fake AppServer reports an exhausted quota. The owner records
`WAITING_FOR_QUOTA` without creating an Attempt or invocation. After the disposable fixture marks
the profile available and moves the durable wait record to a due timestamp, the owner observes fresh
availability and only then starts the Codex turn. The Task reaches `WAITING_FOR_APPROVAL` with one
successful Attempt, then STOP exits 0 and releases the owner lock. The Task snapshot contains only
the Codex Agent; the current Project configuration retains its required offline fixture Agent, which
cannot be selected by that snapshot. The fake wrapper requires a fresh quota observation before its
turn and records that proof in a fixed profile-local marker. The test advances the due index instead
of waiting for a real reset time, and proves one delivery path only.

The offline composition suite passed 12 tests. The installed-wheel profile-switch and due-wait
owner regressions each passed 1 test. The source-external wheel build, scoped Ruff lint/format,
targeted mypy and `git diff --check` passed. No live Codex, account or model access, paid action, or
external write was used. Full quota-wait timing, error/stale observations, restart/revocation,
duplicate/no-eligible bucket cases, P3 containment and R1/M2 acceptance remain open. See [MASTER_PLAN
section 267](MASTER_PLAN.md#267-m2-r1-due-quota-wait-rechecked-by-installed-fake-owner-offline-2026-11-10).

### M2-T1. Expose the Product task and result path

The protected Product API now provides bounded read-only Project discovery for the Product UI,
limited to bound Project ID, name and current revision. The read-only Product UI displays bound
Projects, paged Tasks and exact Task details, and can queue Product Task, cancellation and resume
requests. Eligible artifact metadata links to the server-verified attachment download. Runtime controls
remain unavailable in the Product UI. Task detail exposes a metadata-only review candidate when
eligible; the UI can show its report and submit an explicit decision, and POST still revalidates. See
[MASTER_PLAN section 288](MASTER_PLAN.md#288-m2-product-review-decision-ui-2026-11-11),
[section 287](MASTER_PLAN.md#287-m2-product-review-report-viewer-2026-11-11),
[section 286](MASTER_PLAN.md#286-m2-product-review-report-read-api-2026-11-11),
[MASTER_PLAN section 285](MASTER_PLAN.md#285-m2-product-review-target-metadata-2026-11-11),
[MASTER_PLAN section 284](MASTER_PLAN.md#284-m2-product-artifact-download-ui-2026-11-11),
[MASTER_PLAN section 283](MASTER_PLAN.md#283-m2-product-task-resume-ui-2026-11-11),
[MASTER_PLAN section 282](MASTER_PLAN.md#282-m2-product-task-cancellation-ui-2026-11-11),
[section 281](MASTER_PLAN.md#281-m2-product-task-submission-ui-2026-11-11),
[section 280](MASTER_PLAN.md#280-m2-product-task-read-only-ui-2026-11-11) and
[MASTER_PLAN section 279](MASTER_PLAN.md#279-m2-t1-product-project-discovery-api-2026-11-10).

Status: the Product Task API behavior contract is independently reviewed and user-approved on
2026-11-09; see [M2_PRODUCT_TASK_API_PROPOSAL.md](M2_PRODUCT_TASK_API_PROPOSAL.md). Accepted
submissions received while Runtime is STOPPED or STOPPING and Task-scoped resume requests received
while Runtime is STOPPED or STOPPING are durably queued until the next START. Neither request may
dispatch in the stopping generation. The [durable queue protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md) is
independently reviewed and accepted. The pure submission request envelope, standalone SQLite
Product submission store, one-record owner reconciler, and tracked owner-loop queue integration are
implemented offline. Each tracked turn fairly checks Project queues before scheduler discovery and
reconciles at most one record. The helper holds generation admission through marker verification and
does not dispatch; the scheduler can discover the Task on a later turn. Abandoned startup recovery
skips only exact pristine QUEUED submit crash states and fails closed on mismatched, advanced,
cross-kind, or unreadable evidence. Product Runtime resources open explicitly provisioned existing
queues and pin their file identities in the parent/child fixed-resource digest v4. Protected
queue-only Product submission, resume, and cancellation POST routes, bounded Project-scoped Task
list GET, read-only Task detail GET, and verified artifact-byte GET are implemented in
an explicitly composed app and exposed by the launcher only through explicit Product flags; they
require existing Product Runtime resources, and POST also requires server-owned exact-revision
snapshot bindings. GET reads current TaskStore heads only and omits queued submissions without a
Task record. The detail GET returns exact Task journal facts including the pinned snapshot ID, the
current Run summary only when its exact scope resolves, and up to 128 Task-declared artifact metadata
records from exact execution history lookup; it exposes no paths or bytes and does not claim byte
verification. Snapshot ID and journal revisions do not provide complete configuration, review, or
closure provenance. It fails closed on missing or mismatched history and gives fixture/foreign Tasks
the same not-found response. The artifact-byte GET locates an exact declared reference and refuses
reused IDs with multiple Run scopes. It returns bytes only after exact metadata, 16 MiB size and
SHA-256 verification; unsafe MIME or missing/corrupt/oversize content fails closed. Range headers
receive the full artifact, not a partial response. Default and fixture launcher modes do not compose
Product resources. Startup refuses missing resources and invocation-store migration; it does not
start Runtime. The standalone Product cancellation request envelope and SQLite intent store are
implemented offline. The cancellation database is the tenth fixed Product resource under digest
v4, and a queue-only cancellation POST verifies exact Project/Task scope and returns its durable
receipt. The route does not signal or dispatch a provider or change Task/Run state. The owner
delivers retained requests across queued and active Tasks, drains scheduler and resume visits before
projection, and closes only from journal evidence. STOP precedence is preserved, and requests
received during STOPPED or STOPPING wait until the next START. Interrupted resume claims are settled
idempotently from exact terminal closure and Attempt evidence. Coordinated Project sweeps keep
bounded history scans from starving scheduler turns. Product review decisions are available in the UI
after opening the exact published report; end-to-end acceptance remains open.
The review POST
accepts only the decision and exact result artifact ID/digest, derives `operator.local`, calls
`ProductRunner.record_review` with those expected facts, and returns a no-store receipt only after
the Task, terminal Run and closure evidence verify. Exact replay resumes fixed-point closure;
changed decision or result identity conflicts. This route never dispatches. See the
[Product cancellation storage protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md).
ProductRunner now has a tested
core resume facade and an isolated recovery-only reconciler for exact earlier-generation
`ADMITTED` claims. The reconciler compares historical Task/Run revisions, ordered Attempt lineage,
invocation receipts and action facts before recording `NO_DISPATCH`, `DELIVERED`, or `UNRESOLVED`.
It never enters the forward path, and a later owner turn may form a distinct claim only after
`NO_DISPATCH`. Both facades are called by the Runtime owner loop. The loop alternates submission
and resume queue priority, rotates Project order, processes at most one queue record per turn, and
allows scheduler discovery only after both selected queue checks are idle. This offline integration
does not close P3 host recovery acceptance or live Codex use.
The pure
`ProductTaskResumeRequest` envelope and standalone SQLite request/claim store are implemented and
independently accepted offline. The store has bounded Project scans, immutable request and claim
history, atomic event/projection writes, recovery-only delivery, and no dispatch authority. A
separate Task-resume storage and crash-delivery protocol is independently reviewed and accepted in
[PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md). Its v3 fixed
binding includes explicitly provisioned `product-task-resumes.sqlite`; Runtime open never creates
it. The queue-only resume POST records a Task-scoped request and returns a durable receipt, but does
not deliver it. Cancellation storage is independently accepted; its queue-only POST returns a
durable `REQUESTED` receipt without route-level delivery or outcome projection. The owner delivers
these requests offline as described above. Resume and cancellation stores require explicit
provisioning. Digest v4 includes the tenth store, `product-task-cancellations.sqlite`.
A cleanly STOPPED v3 owner may start with the v4 resource set after cancellation-store provisioning.
An abandoned or recovery-fenced v3 owner must be recovered with the original nine-store v3
implementation before provisioning the tenth store. A v2 owner must first complete the earlier
v2-to-v3 resume-store transition with its original eight stores. A v1 owner must first complete the
earlier v1-to-v2 submission-store transition. Product review UI and complete integrated Task
delivery remain open.
Depends on: P3 and accepted Product catalog/runner contracts. Boundary: `control_plane/` Product
service/API/operator surface, using existing catalog, Task/Run journals and Runtime command service.
Implement the accepted additive request/status/cancellation/review contract. Keep fixture routes
and fixture provenance separate; no default catalog/store creation or ambient profile import.
Result: validated Product submission, queued/running/waiting/recovering status, cancel, artifacts
and stored acceptance/review are reachable through one supported operator/API path.
Accept: duplicate submission, cross-Project access, missing approval, stale configuration, STOP,
post-commit response loss and repeated cancellation preserve exact durable facts. Review must bind
the stored decision to the exact artifact ID, digest and report head; exact replay completes closure,
while changed decision/result identity and a moved workspace head fail closed. A provider final
message alone never closes a Task. Initial implementation remains fake-backed.

#### M2-T1a. Exercise Product API submission through installed owner reconciliation

Status: Implemented as an offline test-only slice in `b631691` and independently reviewed. This does
not close M2-T1. Owner: junior_worker. Worktree: branch `test/m2-t1-api-owner-delivery`, path
`/home/sr/Projects/Workspace/agent-harness-worktrees/m2-t1-api-owner-delivery`.
Depends on: accepted M2-T1 behavior and the implemented fixed-fake submission queue, owner
reconciler, and Product API composition. No live provider, model turn, external account action,
or v2 migration is in scope.
Boundary: one new test module, `tests/unit/test_product_task_api_owner_integration.py`; production
changes require a lead decision if the test exposes a defect.
Result: an exact Product Task POST survives a simulated response loss after commit, retries to the
same durable receipt, then the fixed-fake installed owner reconciles that request into the exact
Task and initial Run visible through the Product API. Stop the owner and verify its lock is released.
Accept: use explicitly provisioned SQLite resources and one exact server-owned snapshot binding;
prove one retained submission after exact retry, `QUEUED` before START, `RECONCILED` after owner
delivery, exact Task/Run/snapshot lineage, no duplicate Task or Run, honest API reads, no provider
Attempt while the fixed fake quota observer is UNKNOWN, and a clean STOP. This is a submission-to-
owner integration slice only; it does not accept review closure, full T1, full P3, live Codex, or
systemd/cgroup containment.
Checks: focused new test, scoped Ruff lint/format, and `git diff --check`. Record any unrun check.

Evidence: the ASGI test wrapper buffers the committed 202 response without forwarding it, then raises
an `OSError` outside the application. The exact retry returns the retained receipt and Task ID. The
fixed-fake owner reconciles the request; API Task detail/list and TaskStore show one Task with the
same snapshot and initial `run.1`. The Run has no Attempts. A direct query of the configured fake
quota observer returned `UNKNOWN`, but this test does not prove that the owner visited the quota gate
or invoked that observer. The owner STOP returned success with exit code 0 and an available lock; a
finalizer also attempts STOP if START raises after spawn. Focused pytest passed (1 test), Ruff lint
and format passed, `git diff --check` passed, and the independent critic reran the focused test and
approved. This offline evidence does not establish live-provider behavior or systemd/cgroup
containment; full T1 and P3 remain open. See [MASTER_PLAN section 307](MASTER_PLAN.md#307-m2-t1-product-api-submission-replay-through-fixed-fake-owner-reconciled-offline-2026-11-11).

#### M2-T1b. Exercise Product report-to-review API sequence

Status: Implemented as a fake-backed API-sequence test in `4fcf5bc` and independently reviewed.
This does not close M2-T1. Owner: junior_worker. Worktree: branch
`test/m2-t1-review-closure-integration`, path
`/home/sr/Projects/Workspace/agent-harness-worktrees/m2-t1-review-closure-integration`.
Boundary: one integration test in `tests/unit/test_product_task_submission_api.py`; no production
changes, live provider, model turn, external account action, or v2 migration.
Result: read the canonical current report through the Product API, submit its exact result identity
for approval, verify API-visible fake Task/Run closure evidence, and replay the same decision.
Accept: the route returns the canonical report target; the exact artifact ID/digest is accepted;
the API reports COMPLETED Task/Run state with matching fake stored review evidence; exact replay
leaves retained facts unchanged; a changed result artifact ID is rejected without changing the
decision or closure.
Checks: focused test, scoped Ruff lint/format, and `git diff --check`.

Evidence: the API sequence test reads the exact report and uses its returned artifact ID/digest for
the approval POST. It verifies COMPLETED Task/Run state, the stored decision and closure Run
revision, exact response replay with no mutation, and 409 refusal for an altered artifact ID while
the retained review and Run remain unchanged. The test uses `FakeReviewRunner` and in-memory stores;
it does not prove real ProductRunner closure persistence, changed artifact-byte refusal, or moved
workspace-head refusal. Focused pytest passed (1 test), scoped Ruff lint/format and `git diff --check`
passed, and the independent critic reran the test and approved. This is partial API-level offline
evidence only; full T1 and P3 remain open. See [MASTER_PLAN section 308](MASTER_PLAN.md#308-m2-t1-product-report-to-review-api-sequence-tested-offline-2026-11-11).

#### M2-T1c. Exercise real ProductRunner review API closure

Status: Implemented as an offline test-only slice in `631a285` and independently reviewed. This does
not close M2-T1. Owner: junior_worker. Worktree: branch
`test/m2-t1-real-review-closure`, path
`/home/sr/Projects/Workspace/agent-harness-worktrees/m2-t1-real-review-closure`.
Boundary: one new test module, `tests/unit/test_product_review_api_real_runner_integration.py`;
no production changes, live provider, model turn, external account action, or v2 migration.
Result: the actual ProductRunner produces a persisted result with FakeProviderAdapter and real
SQLite-backed stores; the Product API reads the canonical report, refuses approval at a moved Git
head, accepts exact approval after restoring the published head, and replays the decision.
Accept: verify exact report artifact ID/digest/head binding, moved-head refusal without a review,
persisted Task/Run/review/closure evidence, exact replay without mutation, and altered artifact-ID
refusal without mutation.
Checks: focused test, scoped Ruff lint/format, and `git diff --check`.

Evidence: the test uses `product_runner_support.make_env` for SQLite stores and a real Git
WorkspaceManager, a deterministic AVAILABLE observer, the actual ProductRunner, and only the
FakeProviderAdapter. It verifies the canonical report target, 409 refusal after an empty commit moves
the workspace head, successful approval after restoring the published head, persisted COMPLETED
Task/Run/review and closure Run revision, exact replay with no record changes, and 409 refusal for an
altered artifact ID with no mutation. Focused pytest passed (1 test), scoped Ruff lint/format and
`git diff --check` passed, and the independent critic reran and approved the change. The test uses a
test-only API resource wrapper and does not exercise the full Runtime resource factory or owner
process, byte tampering, or restart after partial closure. This is offline evidence only; full T1 and
P3 remain open. See [MASTER_PLAN section 309](MASTER_PLAN.md#309-m2-t1-real-productrunner-review-api-closure-and-moved-head-refusal-tested-offline-2026-11-11).

#### M2-T1d. Exercise installed fixed-fake owner through exact review closure

Status: Implemented as an offline test and owner-retry slice in `afe3563`; independently reviewed.
This does not close M2-T1, P3, or live admission. Branch: `test/m2-t1-api-owner-e2e`.
Boundary: `src/agent_harness/runtime/product_owner.py`,
`tests/unit/test_product_runtime_resource_factory.py`,
`tests/unit/test_product_task_api_owner_integration.py`, and this plan plus README/Master Plan
status. No live provider, account, credential, model turn, paid
action, or host process-containment claim is in scope.
Result: an API submission is retained and retried idempotently, then delivered by the installed
`FIXED_FAKE_V1` owner to one FakeProviderAdapter Attempt and published result/report. The API reads
the exact report, approves its artifact ID and digest, and closes the SQLite-backed Task and Run.
Exact review replay leaves retained facts unchanged; a changed result identity is refused. The owner
remains running through review and stops cleanly.
Accept: preserve the default UNKNOWN quota observation and inject AVAILABLE/SUBSCRIPTION_INCLUDED
only through the test-only child bootstrap with `TEST_FIXTURE` evidence; verify one Task, Run and
Attempt with exact snapshot/provider lineage; verify report target and workspace head; verify
COMPLETED Task/Run/review/closure facts and exact replay/conflict behavior; then verify STOPPED,
child exit code 0, and owner-lock release. A deterministic owner-loop regression verifies that a
single `RunnerBusy` scheduler visit becomes IDLE and the next visit can stop normally. The owner
catches only `RunnerBusy` around `scheduler.run_one`; queue, fencing and other scheduler errors
retain their existing fail-closed path.
Checks: source-external Python 3.13.12 installed-wheel owner regression (1 passed) and complete API
owner module (2 passed); scoped Ruff lint/format; three-file mypy comparison against baseline; and
`git diff --check`. The full repository mypy command retains 48 baseline diagnostics with no new
diagnostics from this slice. Five broader owner-loop timeout tests also reproduce unchanged on
baseline `d464511`; this slice does not resolve them.

Evidence: before the child-only quota override, the default observer remains UNKNOWN for both
availability and billing. The child uses `agent.fake`, `FakeProviderAdapter`, and an explicit
test-only quota fixture. The Task API returns the retained QUEUED receipt, exact retries preserve
the same Task ID, and the installed owner reconciles it into one Task with `run.1` and one successful
Attempt. The test verifies the invocation receipt, result artifact digest, report head, persisted
review and closure revisions, unchanged exact replay, and 409 refusal for a changed artifact ID.
Before STOP, the owner process is observed alive and has no terminal record; STOP returns success,
exit code 0, and an available owner lock. A traced earlier failure identified `RunnerBusy` from
`ProductRunner.recover` during concurrent API review. The owner now returns IDLE for that precise
transient scheduler contention so the next visit rereads durable state. The isolated wheel checks
and independent review passed. Five wider owner-loop tests time out identically on the unchanged
baseline, so they are not attributed to this change. This remains offline fake-provider evidence;
full T1, P3 recovery/containment, live Codex, and M2 remain open.
See [MASTER_PLAN section 315](MASTER_PLAN.md#315-m2-t1-installed-fixed-fake-api-task-and-review-closure-2026-11-12).

### M2-T2. Activate the approved Developer and run a real user Task

Depends on: S2 eligibility, R1, T1, and the user's selected real Task. The 2026-11-30 owner
authorization covers named M2 live tests within ordinary quota; it does not supply a new Task goal.
Boundary: existing activation path, the user's selected real Task and its evidence, not a new Role.
Developer v1 is already definition-approved. The prior activation request was rejected by automatic
approval review; do not retry it through another route. Use the supported user-facing approval path
recorded in [the handoff](DEVELOPER_CONTROL_HANDOFF.md#remaining-gates).
Result: an accepted Role performs a real Task through the Product owner, records its artifacts and
supports cancellation and safe continuation. Reuse authorized normal-use evidence for M2-03/04/07/08;
do not add calibration projects. M2-scope crash or quota checks are covered by the 2026-11-30
authorization within ordinary quota. Checks outside M2 require separate authorization. Claim only
the behavior actually observed, with remaining gaps explicit.

### M2-W1. Agree Reviewer/Tester individually

Status: Reviewer/Tester Definition v1 is the approved source (`reviewer_tester_role`). The user approved it on 2026-11-09. Catalog activation is `activate_reviewer_tester`, recorded live in [MASTER_PLAN section 376](MASTER_PLAN.md#376-reviewertester-v1-activated-and-running-live-2026-11-26). The Task sequence is W2.
Depends on: the accepted W1 definition. Activation is recorded in section 376.
Boundary: one versioned Reviewer/Tester Role source definition based on the accepted draft.
Result: a versioned passive Role source definition from the user's accepted draft, covering purpose,
inputs/output verdict and findings, instructions, tools, permissions, skills, limits and read-only
inspection of Developer artifacts. Do not derive it from the development-session critic. Record the
accepted version before activation.
Accept: definition review and mechanical permission tests; no Role evaluation/calibration Tasks.

### M2-W2. Implement the bounded Developer -> Reviewer/Tester workflow

Status: the [workflow contract](M2_REVIEWER_WORKFLOW_PROPOSAL.md) passed independent review and
was user-approved on 2026-11-10. It sets three completed Reviewer/Tester rounds, at most two
Developer rework returns, and a user-review boundary after exhaustion. The runner-loop implementation and live activation are recorded below and in sections 332 and 376. See [MASTER_PLAN section 260](MASTER_PLAN.md#260-m2-w2-bounded-reviewer-workflow-contract-approved-offline-2026-11-10).
Slice 1 of the recorded seven-slice plan, a pure unwired round model, is independently reviewed and
merged (`8f2f309`). That slice did not include storage, graph wiring, or activation; later slices and section 376 do. See [MASTER_PLAN section
321](MASTER_PLAN.md#321-m2-w2-slice-1-pure-reviewer-workflow-round-model-2026-11-12).
Slices 2-5 (canonical artifacts, state derivation, cross-Role handoff writer, role-boundary outcome
in the Product runner loop) are implemented offline with fake Roles, collapsed into one change and
driven by the runner loop without a graph. A01 was amended on 2026-11-24 to derive Product workflow
state from durable stores on each ProductRunner visit. The LangGraph slice and checkpoint projection
are superseded and are not required unless a later decision justifies them. Live activation is
recorded in [MASTER_PLAN section 376](MASTER_PLAN.md#376-reviewertester-v1-activated-and-running-live-2026-11-26). See [MASTER_PLAN section
332](MASTER_PLAN.md#332-m2-w2-offline-workflow-wiring-slices-2-5-collapsed-no-graph-2026-11-24).
Pinned snapshots containing a Reviewer/Tester Agent get effective minimum limits of 6 Steps and 8
model turns; stored Project settings and other Tasks' limits are unchanged.
The development test setup enforces a 120-second per-test timeout. The three-round minimum-limits
and unchanged-result plus rejected-review runner checks now run as separate tests under that default;
see MASTER_PLAN section 340. Read-only Product metadata reviewed on 2026-11-28 records two live
Codex Runs completing three Reviewer/Tester REJECT rounds, two Developer rework returns and the
user-review boundary. One Task has a stored APPROVED user review; the other remains
WAITING_FOR_APPROVAL. Exact metadata is recorded in [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md).
Stale focused fixtures were repaired: closure cases now expect the ExecutionStore to reject forged
terminal-history rewrites, and publication race fixtures append a Step and its Attempt in separate
valid writes. `test_product_closure.py` passes 59 tests and `test_artifact_publication.py` passes 77.
Depends on: accepted W1 definition and role enforcement, R1 and T1; live operation also needs S2
and each Role's separate activation. Boundary: ProductRunner workflow, durable Task/Run/invocation/
artifact state and recovery; any later Product graph is a non-authoritative projection unless
separately adopted by decision.
Result: an independent check produces a durable verdict; REJECT findings return to Developer for
bounded rounds. The accepted [workflow contract](M2_REVIEWER_WORKFLOW_PROPOSAL.md) defines
journal/artifact ordering, store-derived workflow state, round limits and final acceptance ownership.
A Reviewer/Tester verdict does not replace the existing stored user-review completion requirement.
Accept: crashes around verdict/request/report/handoff writes, exhausted rounds, repeated verdicts,
cancellation, revocation and restart cause no duplicate side effects or unbounded loop. Reviewer
cannot edit the result. Use fake Role fixtures for workflow tests; verify real behavior through
authorized use. Integrated failure recovery across cross-Role verdict, request and handoff edges
remains open.

### M2-U1. Review the Product/account UI extension

Status: the user accepted the static M2 proposal at
[docs/ui-review/m2-proposal/README.md](ui-review/m2-proposal/README.md) on 2026-11-10. The proposal
uses fixture states and disabled controls. Product Task read, submission, cancellation, resume and
artifact download UI slices and the recorded Runtime status page are implemented separately. A
bounded keyboard/browser slice fixes mobile route focus and focus retention after asynchronous page
renders; see [MASTER_PLAN section 316](MASTER_PLAN.md#316-m2-u1-mobile-route-focus-retained-through-async-renders-2026-11-12).
Full accessibility, responsive, populated workflow and integrated acceptance remain open.
Depends on: existing M1 tokens/navigation; T1 API and account operation contracts must be agreed
before their controls are implemented. May proceed in parallel with non-overlapping runtime work.
Boundary: representative light/dark screens extending the accepted UI, not a replacement theme.
Result: review account add/login/check/remove, stale/unknown quota provenance, credit-use control,
Product Task/Run/results and separate Runtime controls with the user before substantial UI work.
Accept: clear scope, keyboard focus, contrast, narrow layout, waiting/approval/recovery/failure
states and unavailable capability reasons. No decorative status grants execution permission.

#### M2-U1a. Retain focus through mobile route changes and async renders

Source commit: `a06641c` (`fix: retain page focus after mobile navigation`). Independent review
approved the focus restoration behavior. At 390x844, Enter opens the mobile menu and focuses Close;
Escape closes it and restores Menu focus. Activating a route from the menu focuses its H1. Async
Product Tasks and Runtime reads retain the page H1 after loading; refreshing Tasks restores the
Refresh control. Back/Forward retain the matching heading. Focus outlines are visible, and the
viewport has no horizontal overflow. Theme persistence was also checked through keyboard input.

The browser check used disposable Product state and read-only GET requests. It covered an empty
Tasks result and the recorded Runtime status, not populated workflows, screen-reader behavior,
account operations, or live execution. This is one U1 accessibility/responsive slice, not full U1
acceptance. See [MASTER_PLAN section 316](MASTER_PLAN.md#316-m2-u1-mobile-route-focus-retained-through-async-renders-2026-11-12).

### M2-U2. Implement supported account operations and UI

Status: offline slice implemented on `feat/m2-u2-account-operations`: observe, check (non-turn, injected
verifier), terminal login command display, disable and credit-use off are Product API actions with
UI controls; credit use cannot be enabled until paid-credit opt-in and enforcement exist. The
subscription-only in-turn guard is separately implemented offline. See
[MASTER_PLAN section 362](MASTER_PLAN.md#362-m2-u2-codex-profile-account-operations-2026-11-25) and the
earlier read-only slice in [section 330](MASTER_PLAN.md#330-m2-u2-read-only-codex-profile-status-2026-11-24).
Update 2026-11-25 ([section 364](MASTER_PLAN.md#364-m2-u2-quota-observation-re-enable-and-account-bucket-display-2026-11-25)):
the Check login read-only snapshot is persisted as the profile's latest quota observation with freshness
at read time, re-enable is offered for ELIGIBLE profiles only, and shared catalog account buckets are shown.
Update 2026-11-25 ([section 365](MASTER_PLAN.md#365-m2-u2-runner-quota-observation-persistence-2026-11-25)):
the Codex runner's own read-only quota observation is persisted as the latest observation (origin
RUNNER_OBSERVATION) each time a Task run's quota observation completes, so the status page can show a
current reading without a manual Check login.
Update 2026-11-25 ([section 366](MASTER_PLAN.md#366-m2-u2-create-disabled-codex-profile-2026-11-25)):
create-profile is done: a new profile is created disabled, with an empty Harness-owned home and an
ABSENT credential record, and the owner logs in with the displayed terminal command.
Update 2026-11-27 ([section 386](MASTER_PLAN.md#386-local-codex-profile-retirement-2026-11-27)):
explicit local API retirement is implemented and preserves Agent and snapshot history references.
The Connections UI exposes confirmed local removal and distinct REMOVED/INCOMPLETE feedback, with
retry guidance for incomplete cleanup ([section 387](MASTER_PLAN.md#387-connections-local-codex-profile-removal-control-2026-11-27)).
Remote account/session revocation is not performed by the local retirement action; paid credit use
remains unsupported.
Depends on: U1, S1 and reviewed account API/secret-lifecycle contract; live account mutations need
their existing explicit authorization. Boundary: provider-local supported auth operations,
Control Plane profile service and account UI; no authentication bytes in ordinary config or logs.
Result: create a Harness-owned profile, use the provider's supported login with only explicitly
allowed environment, read login/quota state, disable/remove safely, and display source/freshness.
Credit use is off by default; enabling it cannot bypass scoped limits or unsupported enforcement.
Accept: cancelled/failed login, duplicate account bucket, in-use removal, changed credentials,
revocation, stale quota and redaction. Ordinary refresh performs no model turn. Cover fake-provider
API/browser flows, then separately authorized supported account actions; no native-home copying.

### M2-U3. Complete Product workflows and operating documentation

Status: operating documentation minimum is in README "Operating the Product runtime"; see
[MASTER_PLAN section 333](MASTER_PLAN.md#333-m2-u3-operating-documentation-minimum-2026-11-24).
Product Runtime START/STOP are now exposed in the Product UI/API with explicit Fixed fake (default)
and separately selected/confirmed Codex live execution bases; see the current Runtime update in
[MASTER_PLAN](MASTER_PLAN.md).
This is offline controller integration evidence only; live behavior and full U3 acceptance remain
open. Source commit `0357040` adds the stopped-owner decision to the Product Task API and detail UI.
The route requires the exact Run ID shown with the UNKNOWN Attempt, and the core rechecks that Run
under the owner lock before writing. The operator request also requires `run_id` because Attempt IDs
repeat across Runs. The user must provide a reason and confirm; the result stays FAILED with effects
UNKNOWN and Task RECOVERING. Existing clean STOPPED owner and process-use proof checks remain in
force. Focused API, reconciliation and UI-shell checks passed 201 tests; Ruff, format, scoped mypy,
JavaScript syntax, ASCII and diff checks passed. A headless Chromium workflow against a disposable
mock Product API verified required-reason focus, no POST after blank input or declined confirmation,
and the exact Run ID/reason POST after confirmation. The reloaded Task remained RECOVERING and the UI
reported effects UNKNOWN. This did not exercise the live Product API or cover the remaining navigation,
theme and responsive states; full U3 acceptance remains open.
The supported Product owner CLI START/STOP path now defaults to `FIXED_FAKE_V1`, with an explicit
pinned live Codex selector; see [MASTER_PLAN section 335](MASTER_PLAN.md#335-m2-u3-product-owner-operator-start-stop-path-2026-11-24).
This does not establish live authorization, recovery acceptance, workflow UI acceptance, or
earlier-generation recovery; those remain open. A supported stopped-owner
operator command now records an explicit decision for one UNKNOWN Attempt; see
[MASTER_PLAN section 336](MASTER_PLAN.md#336-m2-u3-stopped-owner-product-attempt-reconciliation-operator-2026-11-24).
Its process-bound path now has offline integration evidence through ProductRunner with disposable
state and a fake systemd/process-use boundary; this does not establish live Codex or systemd
behavior. See [MASTER_PLAN section 342](MASTER_PLAN.md#342-m2-u3-process-bound-attempt-reconciliation-offline-2026-11-24).
The isolated Product operator subprocess also passes a fixed-fake START/STOP round trip over
empty disposable Product projects; no provider or Task is used. See [MASTER_PLAN section 343](MASTER_PLAN.md#343-m2-u3-fixed-fake-product-operator-start-stop-offline-2026-11-24).

Depends on: T1, W2 and U1-U2 contracts; live controls remain gated by S2/T2.
Boundary: existing `control_plane/web/` tokens/components and Product API integration, README and
operator documentation. Result: project configuration/effective context, submit, progress, wait,
approval, cancellation, result/review and Runtime START/STOP/recovery work together in both themes.
Accept: browser navigation, drafts, keyboard/focus, contrast, narrow layout and actual error/wait
states; fixture data cannot appear as real execution. Document supported setup/start/stop,
stopped-owner unknown-effect reconciliation, profile handling and remaining limitations.

### M2-A1. Freeze and accept the one-provider candidate

Depends on: all above cards and every M2-01 through M2-10 outcome in MASTER_PLAN section 7.
Boundary: candidate/evidence record and user review, not release promotion.
Result: identify one candidate commit and component list; map every milestone criterion to exact
offline, installed, browser and authorized live evidence, with no mandatory UNVERIFIED item.
Run the documented locked sync, Ruff lint/format, mypy, full pytest and wheel/sdist build once on
the frozen broad candidate; record environmental skips and prove required OS cases separately. Check
installed-wheel behavior and both UI themes. Reuse valid focused evidence where the baseline and
boundary still match; rerun affected checks after fixes. Lead review precedes the user's M2 review;
independent review is optional except when requested or required by the credential, spending-guard,
or durable-data protections in AGENTS.md. Record explicit acceptance before M3 begins; no automatic
main merge/push.

Evidence record updated 2026-11-28. This inventory does not accept M2, M2-A1, or the release candidate. The candidate result remains unmet because mandatory live and user-review outcomes are open. Current live-check authority is defined in [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md): the 2026-11-04 ten-turn allowance is exhausted; the 2026-11-30 owner decision now authorizes live checks needed for named M2 criteria within ordinary quota and current Product limits, with paid use prohibited.

Baseline: `develop` at `aca6f91`. The owner checkout has uncommitted `AGENTS.md`, `README.md`, `docs/LOCAL_OPERATOR.md`, `docs/M2_DELIVERY_PLAN.md`, and `docs/MASTER_PLAN.md` changes, so no clean M2 candidate is frozen. The commit is a planning baseline only.

Current evidence by section 7 outcome. These labels describe the evidence class and do not accept an outcome:

- M2-01 UNVERIFIED-LIVE. The fixed child environment and config-layer checks have offline coverage. Sections 371-377 record authorized live Product Tasks; section 389 records one direct turn whose config layers and child environment matched the expected values. After that turn, Codex wrote `trust_level = trusted` into the Harness profile config. Full startup-source isolation and resumed-run isolation remain unverified; `isolation.native_config` is UNKNOWN.
- M2-02 OFFLINE-PROVEN / LIVE-INCOMPLETE. The subscription-only guard is accepted offline (MASTER_PLAN section 127). Live records include SUBSCRIPTION_INCLUDED use and a METERED/credit-bearing `codex-work` profile that was quarantined (sections 371-377, 389, 396). No paid-credit use or credit-bearing in-turn signal was exercised. Credit use remains disabled, paid opt-in/enforcement is not implemented, and `billing.metered_controls` is UNKNOWN.
- M2-03 PARTIAL-LIVE / UNVERIFIED. Developer and Reviewer/Tester Tasks ran through the live Product path (sections 371-377), but real-provider process-tree cancellation and timeout behavior were not exercised. `execution.process_containment` remains UNKNOWN. Section 399's private installed-wheel start/stop check is offline evidence. Section 409 adds one host-gated installed-wheel fake-owner active-turn cancellation through real disposable user-systemd scopes. Section 413 verifies fake AppServer timeout, process termination, task-scope disappearance, and STOP/restart through user systemd after retrying the same pending START within its deadline. These checks validate the fake-provider boundary; real-provider containment remains open.
- M2-04 OFFLINE-PROVEN / LIVE-INCOMPLETE. Offline failure and recovery handling is implemented. Live owner recovery after reboot is recorded in sections 372 and 393-396; complete P3 crash, refusal, process-use and cancellation acceptance remains open.
- M2-07 OFFLINE-PROVEN / LIVE-OPEN. Checkpoint continuation and recovery rules have offline evidence. Sections 402-404 verify a due quota wait is refreshed without an Attempt when the only profile is disabled, its Role is revoked, or its current profile revision no longer matches the pinned snapshot. Section 405 verifies a missing wait index triggers a fresh availability observation before one Attempt; sections 406-407 verify an observation error or UNKNOWN response creates a durable retry without an Attempt, and a future reset hint still requires a fresh availability observation when the wait is due. Section 408 verifies cancellation of a due quota-wait Task closes the Task and Run without adding an Attempt, invocation or process-use record. After reboot, recovered live Tasks were reconciled and cancelled (section 372); automatic live continuation after restart or quota wait has not been demonstrated.
- M2-08 OFFLINE-PROVEN / LIVE-OPEN. Profile eligibility and shared-bucket selection have offline evidence. Section 401 adds installed-wheel fake AppServer continuation across distinct accounts from a retained checkpoint and shared-bucket refusal; sections 402-404 check profile, Role, and snapshot-drift restriction re-evaluation during a due quota wait. No automatic live profile switch was observed; `codex-work` remained available during the recorded workflow (section 377).
- M2-09 PARTIAL-LIVE. Section 377 records a live Reviewer REJECT returning to the Developer and a later APPROVE. Read-only Product metadata in [M2_LIVE_ADMISSION.md](M2_LIVE_ADMISSION.md) shows two additional live Codex Runs with three REJECT rounds and two Developer handoffs each. One reached a stored user APPROVED review; the other remains WAITING_FOR_APPROVAL. The bounded live sequence is demonstrated, while integrated crash/restart/cancellation/revocation recovery across cross-Role edges remains open.
- M2-10 OFFLINE-PARTIAL / LIVE-OPEN. Profile create, metadata observation, local retirement and honest non-revocation UI have offline evidence. Pinned v0.172.0 AppServer source has device-code login, but the packaged CLI passes `LoaderOverrides::default()`, loads managed startup config before the handshake, and reloads auth/config/plugin state after success; credential persistence uses `spawn_blocking`. The current launch path does not establish config containment through startup and post-auth reload, so managed UI login remains disabled pending a supported containment path. No login was performed. See [pinned device-auth source research](research/CODEX_DEVICE_AUTH_0.172.0.md) and [upstream AppServer CLI](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/main.rs#L1295-L1305).
- M2-05 OFFLINE-PROVEN / USER-REVIEW-OPEN. Theme, navigation and keyboard evidence plus the 2026-11-28 mock-browser reconciliation flow are recorded in sections 379 and 398. This does not replace review of the frozen M2 candidate.
- M2-06 USER-GATED. There is no frozen candidate or explicit M2 acceptance.

Remaining mandatory/open outcomes before an M2 exit claim:

- Complete live isolation evidence for the current and resumed paths.
- Automatic profile switching after a real quota-ineligible observation, without exhausting quota to force a signal.
- Live billing enforcement remains unverified. Paid use is prohibited; credit use remains disabled.
- Process-tree cancellation and timeout evidence on the live provider path.
- Automatic recovery/continuation after interruption or quota wait, plus remaining P3 failure cases.
- Full M2 account/profile workflow boundaries; remote session revocation is unsupported.
- A frozen candidate and the user's final M2 review.

## Requirement coverage and coordination

| MASTER_PLAN item | Closing cards |
| --- | --- |
| M2-01 | P2, S1-S2 |
| M2-02 | S1-S2, role-specific enforcement in W1-W2 |
| M2-03 | P2-P3, T1-T2 |
| M2-04 | P1-P3, R1, S2, T2 |
| M2-07 / M2-08 | R1 and authorized integrated evidence in S2/T2 |
| M2-09 | W1-W2 |
| M2-10 | U1-U2 |
| M2-05 | U1-U3 |
| M2-06 | A1 |

Critical path: P1 -> P2 -> P3 -> R1/T1 -> T2, with S1 -> S2 gating live use.
W1 discussion and U1 design can advance independently; W2 and U3 must join before A1.
R1 and T1 may run concurrently only after exact file ownership excludes overlapping runner changes.
P1/P2 share interfaces and are sequential. Coordinate any shared catalog/API contracts before
parallel account/workflow implementation. This plan assigns no colleague's active checkout.

Before completion, append the slice's source commit, actual checks, remaining limits and requirement
coverage to MASTER_PLAN, then update this map and README when status or essential behavior changes.
Record independent review when requested or required by the credential, spending-guard, or
durable-data protections. M2-scope live checks are owner-authorized within ordinary quota; paid use
is prohibited. Remaining user decisions are final M2 acceptance and any promotion to `main`.
Developer and Reviewer/Tester definitions and activation are already approved and recorded. Credit
use remains disabled.
