# Agent Harness

A provider-neutral system for running engineering tasks across independently configured projects. One Harness is intended to support application development and projects that create skills, MCP servers, or plugins, with its own instructions, Roles, tools, policies, and execution state.

## First working project: Drupal

The immediate delivery target is a Drupal PR for the owner's existing workflow. The target
includes PHPCS, PHPStan and Psalm results for the proposed commit, its remote Sonar quality gate
and explicit deployment prerequisites. Full Product integration of these checks is pending.
The existing subscription is the budget. Routine model work uses Luna and Terra, Sol is reserved
for rare cases, and only the owner initiates Astra directly.

Run both available local checks against one pinned candidate:

```bash
bash scripts/drupal/delivery_check.sh /path/to/dccourtscode PR_TARGET_REF CANDIDATE_REF
```

The combined command exits 0 when both local checks pass, 1 when PHP checks fail or
REST deployment review is needed, and 2 when a check reports an invocation or setup error. A PHP analyzer or sandbox
failure can also produce exit 1; inspect the individual output. Sonar remains a
separate remote result for the candidate. Each check can also be run separately.

A standalone read-only check for the REST plugin removal case is available now:

```bash
python3 scripts/drupal/rest_rollout.py /path/to/drupal PR_TARGET_REF PR_SOURCE_REF
```

It compares the merge base to the source commit using local Git objects. Exit 0 means no REST
plugin file deletion was found in the conventional directory. Exit 1 requests deployment review,
including a split when a removed resource config matches the removed plugin. Exit 2 means the
comparison could not run. The check cannot observe active configuration on a server.

For DCCOURTS, run the local PHP checks against a commit or branch:

```bash
bash scripts/drupal/php_checks.sh /path/to/dccourtscode CANDIDATE_REF
```

Use the prepared DCCOURTS checkout with its Composer installation, Linux PHP CLI and bubblewrap.
The command extracts the candidate's Git archive, checks its Composer manifests against the
prepared checkout and mounts the local dependencies read-only. Each analyzer runs offline against
the candidate's configuration in a fresh sandbox. The output identifies the commit, local tool
versions and individual PHPCS, PHPStan and Psalm results. A failed analyzer makes the command
exit nonzero after the other checks run. PHPCS warnings follow the project's CI exit policy.
These are local results. Bitbucket can install different versions, and the Sonar quality gate
requires its own result for the same commit.

The Product API exposes an explicit `POST` to
`/api/v1/product/projects/{project_id}/tasks/{task_id}/drupal-rest-rollout`. Supply the current
review target's `run_id`, `artifact_id` and `sha256`, plus the exact `target_commit` for the PR
destination. The check binds the candidate to the verified published report and returns REST
removal findings. Results are not stored, and active site configuration, PHP checks and Sonar
are not inspected by this endpoint.
The Product review screen offers the same check after the published report is loaded. It requires
the full PR destination commit and runs only when explicitly requested; the result is not saved.

## Current status

Status updated 2026-11-30: owner-authorized live Product Tasks have run through the pinned Codex
composition, including Developer and Reviewer/Tester work, review/rework and recovery after a host
reboot (see [MASTER_PLAN sections 371-377](docs/MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25)).
Product UI data and workflows are recorded in [sections 378-385](docs/MASTER_PLAN.md#378-product-dashboard-screen-specifications-2026-11-26).
These dated results do not establish complete live isolation or final M2 acceptance. M2 remains
open. On 2026-11-27 the owner deferred further UI redesign while prioritizing M2 functionality;
the existing functional UI remains in use. Connections now exposes local Codex profile removal with
confirmation and distinct REMOVED/INCOMPLETE feedback; incomplete local cleanup can be retried.
Remote account/session revocation remains unsupported. Paid use is prohibited and credit use remains disabled. See [sections 386-387](docs/MASTER_PLAN.md#386-local-codex-profile-retirement-2026-11-27)
for cleanup limits and checks. The later live recovery observations are recorded in
[MASTER_PLAN sections 392-396](docs/MASTER_PLAN.md#396-generation-35-opened-on-the-same-live-start-command-2026-11-28).
They do not establish complete recovery or M2 acceptance.

Offline work on 2026-11-28 added reboot-aware process recovery, exact Attempt IDs in recorded
execution, Product Runtime START/STOP controls, bounded CLI-version receipt metadata, warning
notification coverage, pinned device-auth source research, and explicit UNKNOWN Attempt reconciliation
from Product Task details and the API. That decision requires the displayed Run ID and a reason,
retains UNKNOWN effects, and leaves the Task in recovery. These changes do not establish live
isolation, spending enforcement, or M2 acceptance.
No provider run was made for the reconciliation UI/API change.

Owner decision 2026-11-30 authorizes live checks needed for M2 within ordinary subscription quota
and current Product limits. Paid use, purchased credits, top-up, and paid fallback are prohibited.
See the [current live-test boundary](docs/M2_LIVE_ADMISSION.md#current-boundary).

A non-turn verification of the existing `codex-work` profile on 2026-11-30 returned ELIGIBLE and
SUBSCRIPTION_INCLUDED; its fresh quota observation was AVAILABLE at 4% of the five-hour window
and 84% of the weekly window. No Task or model turn ran. The Product owner still reports generation
35 RUNNING with its process ABSENT, so no new START was issued while recovery and Task-queue effects
remain unreviewed. See [MASTER_PLAN section 415](docs/MASTER_PLAN.md#415-m2-non-turn-live-profile-check-while-owner-needs-recovery-2026-11-30).

Installed-wheel fake-provider checks now cover distinct-account continuation after fake quota,
shared-bucket refusal, restriction rechecks during a due wait, fresh quota observation after a lost
wait index, durable retry after one quota-read error or UNKNOWN response, fresh availability
checks despite a future reset hint, and due-wait cancellation without new Attempt, invocation or
process-use records. This is partial M2-R1 evidence only; live profile switching and the broader recovery
matrix remain open. See [MASTER_PLAN section 408](docs/MASTER_PLAN.md#408-installed-wheel-owner-cancels-a-due-quota-wait-task-2026-11-28).

A separate host-gated installed-wheel fake-owner case completed normal execution and active-turn
cancellation through real user-systemd scopes using the fake AppServer. This does not establish real
Codex process containment or full P3 recovery. See [MASTER_PLAN section 409](docs/MASTER_PLAN.md#409-host-gated-installed-wheel-fake-owner-cancels-active-turn-through-real-systemd-scopes-2026-11-28).

A host-gated installed-wheel fake-owner timeout case now retries the same pending START after a
bounded startup observation, then verifies a 15-second fake AppServer timeout, process termination,
task-scope disappearance, and clean STOP/restart through user systemd. This is offline fake-provider
evidence; live Codex containment and complete P3 recovery remain open. See [MASTER_PLAN section 413](docs/MASTER_PLAN.md#413-host-gated-installed-wheel-fake-owner-times-out-an-active-turn-2026-11-30).

Offline Product cleanup now handles an exact-unit stop race by avoiding a signal after a matching
terminal or absent observation, or by continuing after one uncertain stop only through child-exit
and the complete two-observation subtree proof. Seven focused offline cases passed; this does not
establish durable empty-process evidence or complete P3 acceptance. See [MASTER_PLAN section 411](docs/MASTER_PLAN.md#411-active-product-exact-unit-stop-race-recovery-2026-11-30).
Pinned Codex App Server source review also found that the current packaged path loads managed
configuration before startup and refreshes configuration after login. Managed UI login remains
disabled until configuration containment is established through both stages. No login was run; see
[M2-10 status](docs/M2_DELIVERY_PLAN.md) and [device-auth research](docs/research/CODEX_DEVICE_AUTH_0.172.0.md).

Abandoned process-bound recovery can re-attest a changed user-manager ControlGroup inode after a
confirmed host reboot and accept a remounted user runtime directory. Same-boot or unknown-boot
runtime directory device changes remain refusals. Offline recovery and journal checks cover this
change; they do not establish complete live isolation or M2 acceptance.

Codex invocation receipts can retain the CLI version observed during initialization. This is audit
text, not a version pin or spending authorization; receipts without it keep their previous format.
See [the adapter contract](docs/CODEX_ADAPTER.md#contract-addition).

The protected `GET /api/v1/product/projects` route lists only the existing Product Runtime's
bound Project IDs, names and current revisions. It does not provision resources; the UI can read
Product Projects, paged Tasks and exact Task details. Use `/ui/?mode=product`
to select Product explicitly; without that parameter the shell uses a configured fixture first and
otherwise attempts Product discovery. The Product view can queue Task, cancellation and resume
requests. Receipts describe request handling, not Task outcomes. Artifact metadata can link to a
server-verified download; metadata alone does not verify bytes. The Product Runtime page reports
recorded journal facts and exposes explicit START/STOP commands. START selects Fixed fake by default;
Codex live is separately labeled and confirmed because it may dispatch queued Tasks and consume
provider quota. Ordinary status reads do not start a provider. See the [current Runtime update](docs/MASTER_PLAN.md#product-runtime-startstop-update).

The Product [dashboard](docs/ui-spec/IMPLEMENTATION.md) includes a paged
Status Board. It opens by default in Product mode and is directly available
at `/ui/?mode=product#tasks`. Select a Project to see its Tasks
grouped by recorded state. Search and counts apply to the current page.
Open a card for exact details or use New Ticket to queue a Task request.
New Tickets can include an optional title shown on the Board. The list never
returns the private Goal.
The Product submission form can preview the current server-selected snapshot's
instruction layers and snapshot Agent candidates. The view omits account
profiles and credential data; it does not claim live Agent eligibility or
selection, and existing Tasks retain their recorded snapshot.
Board and Task links keep their Project when bookmarked or revisited.
Task detail shows the current state and gives direct access to the overview,
recorded execution, results and review, and Task requests. Recorded execution
shows the Steps and Attempts already retained for the current Run.
For a displayed UNKNOWN Attempt in a RECOVERING Task, the detail view asks for a
reason and confirmation before submitting the exact Run ID. It reports FAILED
with effects UNKNOWN and asks you to refresh before another decision after any
refusal.
Runtime shows the recorded owner status. Connections shows Codex profiles,
including catalog state, the freshness of stored quota observations, and a
confirmed local removal action with honest cleanup results.

An offline process-bound reconciliation regression exercises the stopped-owner command through
ProductRunner using disposable state and a fake systemd/process-use boundary. It confirms the Task
remains RECOVERING after the USER decision; it does not establish live Codex or systemd behavior.
See [MASTER_PLAN section 342](docs/MASTER_PLAN.md#342-m2-u3-process-bound-attempt-reconciliation-offline-2026-11-24).
Process-bound resource binding selects eligible Project Agents from the exact START basis; reopened
resources use the persisted owner basis, while the default remains fixed fake. Offline evidence only;
see [MASTER_PLAN section 345](docs/MASTER_PLAN.md#345-m2-process-bound-resource-binding-by-runtime-basis-2026-11-24).
Before an owner exists, the queue-only Product API can bind supported fake or Codex catalog Agents
without selecting a Runtime basis or dispatching work; once an owner exists, its basis controls binding.
See [MASTER_PLAN section 346](docs/MASTER_PLAN.md#346-m2-pre-owner-product-api-queue-composition-2026-11-24).
Product snapshots can now pin the digest of an explicitly supplied Developer tool policy after
checking the approved PRODUCT Developer v1 Role and Agent and exact Project/snapshot identity.
Absent policies keep the prior serialized bytes and provenance digests; the pin does not activate a
Role or grant Developer execution. See [MASTER_PLAN section 350](docs/MASTER_PLAN.md#350-m2-passive-developer-policy-snapshot-pin-2026-11-24).
The optional owner-controlled provider settings file can now retain a bounded list of typed Developer
policy records, but no runtime control or execution path consumes them. See
[MASTER_PLAN section 351](docs/MASTER_PLAN.md#351-m2-developer-policy-source-configuration-2026-11-25).
Developer control admission now requires an exact policy digest pin in the snapshot; legacy unpinned
Developer snapshots refuse, while non-Developer admission is unchanged. See
[MASTER_PLAN section 353](docs/MASTER_PLAN.md#353-m2-exact-developer-policy-admission-pin-2026-11-25).
The private offline control seam also requires an explicit current-policy digest reader and
rechecks it at selection and action boundaries, including before command dispatch and cached
output delivery. At the time of section 355, Product Runtime live composition remained unwired; section 363 later wired the pinned live composition, and sections 371-377 record live use. See
[MASTER_PLAN section 355](docs/MASTER_PLAN.md#355-m2-dormant-developer-grant-rechecks-2026-11-25).
Developer control also pins the approved event recorded in exact snapshot provenance; TEST_ONLY
Roles or Agents refuse, and later reapproval does not authorize old snapshots. This check remains on
the dormant offline boundary.
See [MASTER_PLAN section 356](docs/MASTER_PLAN.md#356-m2-developer-approval-provenance-pin-2026-11-25).
An explicit offline-only policy reader can source digests from one pinned provider-settings
observation and refuses changes or replacement without adopting them. At that 2026-11-25 point, normal/live composition and operator paths remained unwired; later wiring and live use are recorded in MASTER_PLAN sections 363 and 371-377. See
[MASTER_PLAN section 358](docs/MASTER_PLAN.md#358-m2-offline-settings-backed-developer-policy-reader-2026-11-25).
New Product roots provision an empty private Developer ledger directory with mode 0700. Existing
roots only observe it; when present its physical identity is parent/child pinned in resource digest
v5, while roots without it retain exact v4 digest bytes. Offline broker checks that pin after
catalog/grant reads, before effects, and after command input copying. Section 360 added no live Developer wiring; later pinned wiring and live use are recorded in MASTER_PLAN sections 363 and 371-377. See
[MASTER_PLAN section 360](docs/MASTER_PLAN.md#360-m2-offline-developer-ledger-root-pin-2026-11-25).
Task detail exposes a metadata-only review candidate when the selected result is unambiguous. A
separate API reads its verified canonical report. The UI can show that report and explicitly approve
or reject it; a rejected review closes the Task as FAILED. Exact decision retries retain their original
identity, and verified closure remains distinct from the Task detail read. See
[MASTER_PLAN section 288](docs/MASTER_PLAN.md#288-m2-product-review-decision-ui-2026-11-11).
The [Runtime status page](docs/MASTER_PLAN.md#290-m2-product-runtime-journal-status-ui-2026-11-11)
does not check process liveness or readiness. The read-only Codex profiles page
(`GET /api/v1/product/codex/profiles`, [section 330](docs/MASTER_PLAN.md#330-m2-u2-read-only-codex-profile-status-2026-11-24))
shows credential state, the latest stored quota snapshot (from Check login or a Codex runner observation, labeled by origin) with its freshness (or unknown), shared account buckets and the terminal commands; its explicit actions are observe, check, disable and re-enable (ELIGIBLE only), never credit-use enablement.
Operating steps and current limits: [Operating the Product runtime](#operating-the-product-runtime).

Update 2026-11-24: R1-lite fixes this gap inside `ProductRunner` without a storage format change
([MASTER_PLAN section 331](docs/MASTER_PLAN.md#331-m2-r1-lite-quota-failover-inside-productrunner-v2-lite-storage-protocol-superseded-2026-11-24));
the storage-oriented designs below are historical and live use remains unapproved.

An offline owner probe exposed an M2-R1 safety gap (now fixed offline, see above): after a verified quota failure, an
error observing another candidate can leave the Task RUNNING without an observation-retry delay.
A later owner visit loses the in-memory exclusion of the failed profile and may plan another
Attempt after a fresh availability reading. The one-bundle `ExecutionBundle` contract does not
guarantee Attempt order or preservation across revisions, so a simple latest-Attempt guard cannot
establish the missing history. The SQLite ExecutionStore now guards Step/Attempt order and preserved
facts across stored revisions, but it does not verify settled invocation evidence or establish retry
authority. This path is not accepted for live use. See
[MASTER_PLAN section 291](docs/MASTER_PLAN.md#291-m2-r1-attempt-history-authority-gap-2026-11-11) and
[MASTER_PLAN section 292](docs/MASTER_PLAN.md#292-m2-executionstore-step-and-attempt-history-guard-2026-11-11) and
[MASTER_PLAN section 271](docs/MASTER_PLAN.md#271-m2-r1-running-observation-retry-gap-2026-11-10).
An independently reviewed [protocol direction](docs/M2_RUNNING_QUOTA_OBSERVATION_PROTOCOL.md)
describes the intended durable retry and identity boundary; detailed contracts and implementation
remain open. A reviewed [Attempt account-binding design](docs/M2_ATTEMPT_ACCOUNT_BINDING_PROTOCOL.md)
defines retained selection evidence, but its storage migration and provider enforcement are not implemented.
An independently reviewed standalone model validates that evidence and its exact Attempt, Run and
snapshot context without changing existing records. Capture and persistence are still open. See
[MASTER_PLAN section 277](docs/MASTER_PLAN.md#277-m2-r1-attempt-account-binding-context-validation-2026-11-10).
The bounded [Attempt history authority direction](docs/M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md)
is independently reviewed as design only. It defines canonical Product genesis, bounded current-head
reads, settled invocation matching, and a separate explicit-reconciliation basis; the v2 maintenance
fence, durable migration baseline, and runtime changes remain open. See
[MASTER_PLAN section 294](docs/MASTER_PLAN.md#294-m2-r1-bounded-attempt-history-authority-direction-reviewed-2026-11-11).
The [ExecutionStore v2 migration direction](docs/M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md) is
independently reviewed; its maintenance fence, durable baseline and migration are not implemented.
The independently reviewed [maintenance direction](docs/M2_MAINTENANCE_AUTHORITY_PROTOCOL.md)
defines required admission and process fences; no authority or OS enforcement is implemented. A
read-only check of the local systemd manager found lifecycle controls but no nonce-bound lease API;
local AppArmor evidence did not verify a same-UID database fence. The manager-only option remains
unverified and migration stays disabled. See [MASTER_PLAN section 295](docs/MASTER_PLAN.md#295-m2-maintenance-manager-feasibility-assessment-2026-11-11).
ExecutionStore v1 writes now recheck format identity and metadata after taking the SQLite write
lock, preventing a checked writer from writing after an intervening format change. See
[MASTER_PLAN section 276](docs/MASTER_PLAN.md#276-m2-executionstore-post-lock-format-check-2026-11-10).

An installed-wheel fake-owner regression also verifies that two configured Codex profile IDs
with the same account hash do not count as separate quota buckets. After the first quota failure,
the Task waits with one Attempt; the distinct-account switch still succeeds. This is offline
evidence only. See [MASTER_PLAN section 270](docs/MASTER_PLAN.md#270-m2-r1-shared-account-quota-refusal-tested-offline-2026-11-10).

An installed-wheel offline regression now covers owner death while a Product Task waits for quota.
The next owner preserves the waiting Task and dispatches only after a fresh available observation;
the original same-generation path also passes. This fake-provider evidence does not establish live
Codex behavior or OS process containment. See [MASTER_PLAN section 269](docs/MASTER_PLAN.md#269-m2-r1-quota-wait-owner-recovery-tested-offline-2026-11-10).

Progress on 2026-11-12 (offline only; M2 remains open):
- `uv run --locked mypy src tests` is clean again and four stale tests were repaired
  ([MASTER_PLAN section 319](docs/MASTER_PLAN.md#319-m2-static-check-baseline-repaired-2026-11-12)).
  A clean full-suite run on an idle host is still outstanding.
- The supported host cannot open `/proc/<user-manager>/ns/*` without privilege. The unprivileged
  manager-root attestation (no namespace descriptors; V2 `PROVEN_EMPTY` evidence) is implemented
  and merged into `develop` after independent review (no production-code defect); see
  [MASTER_PLAN sections 320 and 324](docs/MASTER_PLAN.md#320-m2-p3-host-finding-user-manager-namespaces-are-not-readable-unprivileged-2026-11-12).
- M2-R1 is implemented as R1-lite inside `ProductRunner`; the [ExecutionStore v2-lite protocol](docs/M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md)
  is superseded and never implemented
  ([section 331](docs/MASTER_PLAN.md#331-m2-r1-lite-quota-failover-inside-productrunner-v2-lite-storage-protocol-superseded-2026-11-24)).
- M2-W2 has a reviewed pure, unwired round model
  ([section 321](docs/MASTER_PLAN.md#321-m2-w2-slice-1-pure-reviewer-workflow-round-model-2026-11-12));
  M2-P3 gained unknown-unit, unknown-effect and process-bound before-intent installed regressions
  ([section 323](docs/MASTER_PLAN.md#323-m2-p3-unknown-unit-unknown-effect-and-process-bound-before-intent-coverage-2026-11-12)).
- A Codex credential eligibility gate (M2-S1c) is merged into develop and independently reviewed
  (Opus, ACCEPT WITH FIXES, the major fix applied); after a Codex token refresh an ELIGIBLE profile is
  quarantined and no verification flow exists yet, so it is effectively disabled ([section 325](docs/MASTER_PLAN.md#325-m2-s1c-codex-credential-eligibility-gate-merged-2026-11-12)).

For the remaining delivery sequence, start with the [M2 execution map](docs/M2_DELIVERY_PLAN.md)
and the [M3-M7 execution map](docs/POST_M2_DELIVERY_PLAN.md). They identify dependencies, implementation
boundaries, failure evidence and user decisions. They are planning documents; product support and
milestone acceptance still require the evidence recorded below and in MASTER_PLAN.

The accepted M2-S1b offline gate refuses Codex Task and quota operations when the selected
profile has a non-null `credential_ref`; it does not resolve secret references or establish
authentication. ProductRunner selection also requires the current full catalog profile to match the
Task-pinned profile and rechecks it across asynchronous restrictions and quota observation. This
does not make the check atomic with later use. M2-S1 remains open pending enforcement evidence.
M2-S2 checks are owner-authorized within ordinary quota; paid use remains prohibited. See the
[current live-test boundary](docs/M2_LIVE_ADMISSION.md#current-boundary) and [MASTER_PLAN section 225](docs/MASTER_PLAN.md#225-m2-s1-profile-drift-refused-during-selection-offline-2026-11-09).

The Codex CLI version pin was removed by owner decision ([MASTER_PLAN section 368](docs/MASTER_PLAN.md#368-m2-remove-the-codex-cli-version-pin-2026-11-25)): the observed CLI version is recorded, never compared. The earlier candidate investigation is in [MASTER_PLAN section 230](docs/MASTER_PLAN.md#230-pinned-codex-cli-candidate-found-2026-11-09). No App Server handshake or live check was run for that candidate investigation; later bounded profile-verification checks and current M2 live-test authorization are recorded in the [live-admission document](docs/M2_LIVE_ADMISSION.md#current-boundary).

M2-P2b-2w through 2aa now provide a private process-bound ProductRuntime composition path across
START registration, fixed child bootstrap, exact binding checks, generation launch, active cleanup,
Task-boundary recovery, and abandoned-owner recovery. Ordinary command registration, controller
construction, and CLI remain fixed-fake; the private process-bound path is selected only by explicit
offline test injection.

A source-external Python 3.13.12 installed-wheel `-I` regression dispatches one fake Codex Task to
`WAITING_FOR_APPROVAL`, stops generation 1 with exit code 0, and verifies lock release. It then
starts generation 2, dispatches a second fake Task, terminates the owner, starts generation 3 through
process-bound recovery, verifies `PROVEN_EMPTY` for the Task and quota process-use records, and stops
generation 3. The test skips when run from source
or when the managed sandbox blocks asyncio socketpair writes. Separately, 11 explicit systemd
user-scope integration tests pass on this host with fake helpers, covering inherited locks, scope
cleanup, escaped descendants, and unit refusal/isolation. This validates the scope-launch layer; it
does not exercise the installed Product owner path with real scopes. The full P3 crash/refusal
matrix, ordinary startup selection and complete P2/P3 acceptance remain open. See [MASTER_PLAN section 222](docs/MASTER_PLAN.md#222-m2-p2-offline-child-composition-implementation-in-progress)
and [section 226](docs/MASTER_PLAN.md#226-m2-codex-systemd-scope-integration-evidence-2026-11-09),
the [accepted transport amendment](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-offline-child-composition-transport-amendment),
and the [M2 delivery map](docs/M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child).

The direct ProductRunner/Codex adapter path also passed 7 tests with the fake AppServer and real
disposable systemd user scopes, including artifact publication and review closure. It does not
exercise installed-wheel Product owner recovery or real Codex execution. See [MASTER_PLAN section
229](docs/MASTER_PLAN.md#229-m2-productrunner-fake-appserver-path-passed-with-real-scopes-2026-11-09).

P3 now has a separate private `CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1` owner composition and child
entrypoint. It remains separate from the fake-port `ProductOfflineComposition`; ordinary startup
still selects `FIXED_FAKE_V1`. The new mode binds real systemd/process-use launch, observation,
cleanup and recovery to its own persisted basis. Cross-mode START/recovery checks refuse before host
observations or Task scans. A host-gated installed-wheel test covers fake Task scope observation,
STOP empty proof and same-mode clean restart. Its fixture now pins private copies of the local
systemd tools and the actual user-manager/cgroup roots. The supported Python 3.13.12 runtime has no
`os.pidfd_open`, so the manager anchor now uses the libc `pidfd_open` wrapper with signed-32-bit PID
validation, explicit ctypes signatures and errno handling. The focused manager-context suite passes
42 tests. The installed-wheel fake-owner smoke was attempted, but child START bootstrap entered
`RECOVERY_REQUIRED` after `PermissionError` opening the system manager's cgroup namespace, before
any provider invocation. Read-only checks also found cgroup and mount namespace descriptors
inaccessible in this execution environment. Its host gate checks those prerequisites; at the time, it
skipped the smoke here. Section 409 records a later successful installed-wheel fake-owner
active-cancellation case through real user-systemd scopes. That case does not establish the full P3
Task, STOP, restart or recovery matrix. The full P3 recovery, crash/refusal and cancellation acceptance
remains open. See [MASTER_PLAN section 409](docs/MASTER_PLAN.md#409-host-gated-installed-wheel-fake-owner-cancels-active-turn-through-real-systemd-scopes-2026-11-28)
and [section 240](docs/MASTER_PLAN.md#240-m2-p3-libc-pidfd-fallback-and-manager-context-host-gate-2026-11-09).
The SQLite Product control reducer and shared ClaimStart/RecoverAbandoned validators now retain and
require the systemd-test basis capsule digest; an offline registration/claim/ready/reopen regression
passes. Full P3 recovery, crash/refusal and cancellation acceptance remain open. See [MASTER_PLAN section
231](docs/MASTER_PLAN.md#231-m2-p3-systemd-backed-fake-owner-test-composition-design-accepted-offline-2026-11-09)
and [section 232](docs/MASTER_PLAN.md#232-m2-p3-systemd-fake-owner-composition-implemented-with-host-gate-2026-11-09).

The private offline fake composition now also accepts one exact test-only AppServer wrapper that
holds a turn until the owner sends `turn/interrupt`. A source-external installed-wheel regression
confirms active cancellation through the Task, Run, Attempt and invocation journals, then completes
STOP. The process-use records remain `OBSERVED` in this case; the test does not claim `PROVEN_EMPTY`,
real systemd containment, or full P3 recovery/cancellation acceptance. See [MASTER_PLAN section
265](docs/MASTER_PLAN.md#265-m2-t1-active-owner-cancellation-interrupts-installed-fake-codex-turn-offline-2026-11-10)
and the [cancellation protocol](docs/PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md).

An additional installed-wheel recovery check injects an unknown profile-inventory entry after
generation 2 owner death. Recovery leaves the START pending, retains generation 2 as
`RECOVERY_REQUIRED`, keeps the owner lock available, and leaves both process-use journals at
`OBSERVED`. Removing the entry and retrying the same START recovers generation 3. Independent
recovery review approved this refusal/retry slice; it does not close P2 or P3 acceptance. See [MASTER_PLAN section
223](docs/MASTER_PLAN.md#223-m2-p2b-2ab-unknown-profile-inventory-refusal-and-retry-tested-offline-2026-11-09).

An installed-wheel fake AppServer regression now kills the generation 1 owner after the fake has
durably received `turn/start` but before it replies. Recovery proves the exact Task and quota
process-use units empty before reconciling the original Attempt as `FAILED` with `UNKNOWN` effects.
The original Invocation remains `DISPATCHED` without a receipt, and the Task remains open and
unreviewed; generation 2 starts and stops cleanly. This is offline fake evidence, not real-provider
turn execution or systemd/cgroup containment. Full P3 and M2 remain open. See [MASTER_PLAN section
312](docs/MASTER_PLAN.md#312-m2-p3-installed-recovery-after-turnstart-acknowledgement-loss-2026-11-11).

An installed-wheel fake AppServer regression now covers owner death after it durably receives
`thread/start` and withholds the acknowledgement. The retained Invocation is `PLANNED` before
recovery; the same START proves the exact Task and quota process-use records empty, then retires the
original Attempt with a runner-authored `NOT_STARTED` receipt and no start time or reconciliation.
The Task remains RUNNING without review or closure, and generation 2 stops cleanly. Here,
`NOT_STARTED` means no Task `turn/start` was submitted; it does not prove whether the provider
created a server-side session or what billing/resource effects occurred. The paired turn-start and
thread-start checks pass against the source-external installed wheel. This is fake-provider evidence,
not live Codex, billing, or systemd/cgroup acceptance. Full P3 and M2 remain open. See
[MASTER_PLAN section 314](docs/MASTER_PLAN.md#314-m2-p3-installed-threadstart-acknowledgement-loss-recovery-2026-11-12)
and the historical [section 313](docs/MASTER_PLAN.md#313-m2-p3-thread-start-experiment-left-unaccepted-2026-11-11).

An installed-wheel fixed-fake P3e regression also simulates a duplicate `runtime-owner.lock`
descriptor held past the original owner's death. The exact recovery START remains pending without a
new child while the inherited descriptor holds the lock, then the same START recovers generation 2
and stops cleanly after release. This does not establish Product-created fork behavior or
process-tree containment; see [MASTER_PLAN section 317](docs/MASTER_PLAN.md#317-m2-p3e-retry-waits-for-inherited-runtime-owner-lock-descriptor-2026-11-12).

A separate source-external installed-wheel regression now covers `CODEX_PROCESS_BOUND_V1` parent
death after the exact START and launch basis are durable but before `Popen`. The exact retry reaches
generation 1 and stops cleanly; `RecoveryCapsuleV2` is captured during successful child startup
and validated afterwards. This adds offline pre-spawn evidence only and does not prove the host
systemd/cgroup launch path, process-tree containment, the full P3 matrix or M2 acceptance. See
[MASTER_PLAN section 318](docs/MASTER_PLAN.md#318-m2-p3j1-process-bound-retry-after-pre-spawn-parent-crash-2026-11-12).

The offline child-composition contract now also requires a complete code-owned set of fake process
ports before abandoned recovery or ClaimStart: manager/anchor capture, exact-unit stop and
observation, subtree and inventory observation, and fake AppServer spawn. The concrete supervisor,
process/journal witnesses, and durable recovery proof writer remain in control. The private fake-only
composition is implemented across parent START registration, fixed child bootstrap, startup
validation, active cleanup and abandoned recovery. Installed-wheel evidence covers one active Task
STOP/drain, one interrupted-owner recovery and unknown inventory refusal followed by retry. The full
P2/P3 failure matrix and ordinary Codex startup selection remain open. See [MASTER_PLAN sections
221-223](docs/MASTER_PLAN.md#221-m2-p2-offline-child-composition-os-port-completeness-amendment-accepted-2026-11-09).

An offline contract for active-generation Task-boundary recovery is accepted. It requires a fresh
profile recovery-lock pass, stable journal proof, and issuer-backed one-use consumption under
admission; the private process-bound composition implementation is accepted offline. Ordinary
startup remains fail-closed. See [MASTER_PLAN section 215](docs/MASTER_PLAN.md#215-m2-p2b-2y-active-generation-task-boundary-recovery-pass-contract-accepted-offline-2026-11-09).

A private offline recovery session can select one Task process use by exact invocation key,
validate the complete generation journal, and retain the caller fence and profile recovery lock
until the caller exits its async context. The legacy batch API still releases its lock before
returning. See [MASTER_PLAN sections 217-218](docs/MASTER_PLAN.md#217-m2-p2b-2y-exact-invocation-lock-held-recovery-primitive-implemented-offline-2026-11-09).

M2-P2b-2z adds an optional typed proof-consumer port to ProductRunner. When configured, automatic
recovery and explicit Attempt reconciliation call it under generation admission before
proof-dependent Task writes. The current ProductRuntime generation does not configure an issuer or
consumer on ordinary startup. The private process-bound owner composition now wires an active Task
recovery issuer and consumer for offline composition tests. It requires the same visit's completed
cleanup witness, RUNNING/open admission, one exact invocation and a stable complete journal, and
retains the recovery lock through admission-bound consumption. Ordinary startup still selects
`FIXED_FAKE_V1`, so this does not enable Codex START or live provider work. See [MASTER_PLAN
section 216](docs/MASTER_PLAN.md#216-m2-p2b-2z-productrunner-proof-consumer-gate-implemented-offline-2026-11-09)
and [section 219](docs/MASTER_PLAN.md#219-m2-p2b-active-task-boundary-recovery-wired-offline-2026-11-09).

The user accepted the static M2 UI design at
[docs/ui-review/m2-proposal/README.md](docs/ui-review/m2-proposal/README.md) on 2026-11-10. It
remains a fixture; the account, Task, and Runtime screens are not product controls. Implementation
and accessibility, responsive, and end-to-end verification remain open.
The Product Task API behavior contract is independently reviewed and user-approved in
[docs/M2_PRODUCT_TASK_API_PROPOSAL.md](docs/M2_PRODUCT_TASK_API_PROPOSAL.md). Submissions received
while Runtime is STOPPED or STOPPING and Task-scoped resume requests received while Runtime is
STOPPED or STOPPING wait durably for the next START. Neither request may dispatch in the stopping
generation. Task-scoped resume storage and delivery are separate from the implemented submission
queue path. The pure `ProductTaskResumeRequest` envelope and standalone SQLite resume store are
implemented and independently accepted offline. The resume database is an explicitly provisioned
ninth fixed Product Runtime resource pinned by digest v3. A queue-only Task resume route
records an exact Project/Task/request identity and returns its durable receipt. A ProductRunner core
facade now performs recovery-first delivery under one Task lock and process-use lease, records
bounded claims, and defers requests with claims that still require reconciliation. After a
`NO_DISPATCH` result, a later turn may form a distinct claim. Its recovery-only claim reconciler
verifies exact earlier-generation `ADMITTED` claims against historical Task/Run revisions, Attempt
lineage, invocation records and action facts. It records only
`NO_DISPATCH`, `DELIVERED`, or `UNRESOLVED`; it never re-enters the forward path, and a later owner
turn may create a distinct claim only after `NO_DISPATCH`. Both the facade and reconciler are wired
into the Runtime owner loop, which fairly alternates submission/resume queue priority and processes
at most one queue record per turn. Project cursors traverse bounded pages across terminal requests;
the scheduler waits until each pinned scan completes, and STOP drains settled resume outcomes. See
the accepted
[resume-store protocol](docs/PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md) and
[MASTER_PLAN section 263](docs/MASTER_PLAN.md#263-m2-t1-resume-owner-pagination-and-stop-drain-fixes-accepted-offline-2026-11-10).
The pure submission request envelope and a separate SQLite Product submission queue are implemented
and independently accepted offline. The queue pins canonical request data, snapshot and Task ID,
supports bounded Project pages, and records caller-verified `QUEUED` to `RECONCILED` evidence. It
does not create Tasks or Runs by itself. A one-record owner-side reconciler calls idempotent
`submit`, verifies the authoritative Task and initial Run, and writes the reconciliation receipt
while generation admission is open; it does not dispatch. The tracked Product owner turn now checks
the exact active generation, owner lock, resources, manifest and provider configuration before
reading Project queues. It checks queues fairly before scheduler discovery, reconciles at most one
record per turn, and admits no scheduler visit until the durable marker exists. Abandoned startup
recovery skips only the exact pristine QUEUED Task/Run states from `ProductRunner.submit`;
mismatched, advanced, cross-kind, or unreadable queue evidence fails closed. Product Runtime
resources open the queue at the fixed
`product-submissions.sqlite` path, and the parent/child fixed-resource digest pins it. The separate
`product-task-resumes.sqlite` store is pinned by digest v3. Product cancellation intent storage is
also included as the tenth explicitly provisioned fixed resource under digest v4. Its queue-only
API route and offline owner delivery are implemented. The owner drains scheduler and resume visits,
projects cancellation from retained journals, and defers requests across STOP. An installed-wheel
fake-owner sequence now joins API submission through a FakeProvider result and report to exact
review closure, replay/conflict checks, and clean STOP. This is one offline integration path; full
T1 acceptance remains open. See [MASTER_PLAN section 315](docs/MASTER_PLAN.md#315-m2-t1-installed-fixed-fake-api-task-and-review-closure-2026-11-12)
for the integration evidence. Cancellation delivery details are in the
[Product cancellation storage protocol](docs/PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md) and
[MASTER_PLAN section 264](docs/MASTER_PLAN.md#264-m2-t1-product-task-cancellation-owner-delivery-implemented-offline-2026-11-10).
Eight protected Product Task routes are implemented in
[control_plane/product_api.py](src/agent_harness/control_plane/product_api.py):
`POST /api/v1/product/projects/{project_id}/tasks` and
`GET /api/v1/product/projects/{project_id}/tasks`,
`GET /api/v1/product/projects/{project_id}/tasks/{task_id}`,
`GET /api/v1/product/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}`,
`GET /api/v1/product/projects/{project_id}/tasks/{task_id}/review-report`, and
`POST /api/v1/product/projects/{project_id}/tasks/{task_id}/review`, plus
`POST /api/v1/product/projects/{project_id}/tasks/{task_id}/resume` and
`POST /api/v1/product/projects/{project_id}/tasks/{task_id}/cancel`. Submission, resume, and
cancellation POSTs queue intent only. Review accepts only a decision plus the exact result artifact
ID and digest. Its actor is the server-owned `operator.local`; it returns only after the exact
review, terminal Task, Run and closure evidence verify. Exact replay completes fixed-point closure,
changed decisions or result identity conflict, and the route never dispatches. The resume and
cancellation bodies accept only
`client_request_id`, resolve the exact Project-scoped PRODUCT Task, and return a 202 no-store
receipt. The cancellation receipt reports request identity, sequence, `REQUESTED`, and timestamp.
It does not change Task or Run state, call ProductRunner, dispatch, or signal a provider. The list reads a
bounded page of current Product Task journal records and omits queued submissions without a Task
record. Detail returns the exact Task journal snapshot ID, inputs, state, revision, and timestamps;
it returns the exact current Run summary when its scoped execution bundle resolves, and bounded
metadata for Task-declared result and validation artifacts found in execution history. Detail
exposes no artifact bytes or paths and makes no byte-verification claim. Missing or mismatched
history fails closed. Artifact GET returns bytes only for an unambiguous Task-declared reference after
`read_verified_artifact` confirms exact metadata, size and SHA-256. It sets safe MIME, length, digest,
no-store, nosniff, and attachment headers; unsafe MIME and missing/corrupt bytes fail closed. Range
requests receive the full response and are not honored. GET routes do not write, reconcile, dispatch,
recover, or start an owner. All routes are available only when the application is explicitly
composed with existing Product Runtime resources; POST also requires a server-owned Project-revision
snapshot selector on submission POST. The launcher
exposes these routes only in an explicit Product mode configured with an existing state root,
Runtime ID and exact Project-revision snapshot bindings. Startup refuses missing resources and
invocation-store migration; it does not start Runtime. The default launcher and fixture mode do not
compose Product resources. The review route, UI decision flow and server-owned actor mapping are
implemented offline. The Runtime owner now delivers queued resume
requests through the recovery-first ProductRunner facade. It alternates submission/resume queue
priority, rotates Project order, reconciles an abandoned ADMITTED claim alone, and permits a later
delivery only after exact NO_DISPATCH evidence. The cancel POST only queues intent. The owner
signals matching scheduler and resume visits, drains them, then applies cancellation from retained
journals. It settles interrupted resume claims only from terminal closure and Attempt evidence.
Requests accepted during STOPPED or STOPPING wait for the next START. A source-external installed-
wheel fake Codex owner regression also verified queued resume delivery with ADMITTED/DELIVERED claim history,
WAITING_FOR_APPROVAL, STOP/drain, and later interrupted-owner recovery. This is offline evidence;
P3 host recovery, R1 profile switching, live Codex use, and full T1 acceptance remain open.
The accepted [T1 submission queue protocol](docs/PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md) defines
its boundary.
Submission, resume, and cancellation stores require explicit provisioning; Runtime open never
creates them. A cleanly STOPPED v3 owner can start with the v4 resource digest after the cancellation
store is provisioned. An abandoned or recovery-fenced v3 owner must be recovered with the v3
implementation while its original nine stores remain intact; the v4 digest intentionally refuses
old abandoned-owner recovery. A v2 owner must first complete the earlier v2-to-v3 resume-store
transition with its original eight stores. A v1 owner must first complete the earlier v1-to-v2
submission-store transition. Resume and cancellation owner-loop delivery are implemented offline. A
new offline Product API/owner integration test covers a lost post-commit submission response, exact
replay, fixed-fake owner reconciliation, and API-visible Task/Run identity. It does not verify an
owner quota-gate visit or complete review delivery; full T1 remains open. The review POST and
decision UI are implemented offline. One route-only sequence uses in-memory `FakeReviewRunner`
stores to check canonical-report read, exact approval replay and changed artifact-ID refusal. A
second offline sequence uses the actual ProductRunner, SQLite-backed stores, FakeProviderAdapter and
a Git workspace to verify persisted closure, moved-head refusal and replay; it does not exercise the
owner process or restart after partial closure. See the [T1a
delivery card](docs/M2_DELIVERY_PLAN.md#m2-t1a-exercise-product-api-submission-through-installed-owner-reconciliation),
[T1b delivery card](docs/M2_DELIVERY_PLAN.md#m2-t1b-exercise-product-report-to-review-api-sequence),
[T1c delivery card](docs/M2_DELIVERY_PLAN.md#m2-t1c-exercise-real-productrunner-review-api-closure),
[MASTER_PLAN section 307](docs/MASTER_PLAN.md#307-m2-t1-product-api-submission-replay-through-fixed-fake-owner-reconciled-offline-2026-11-11),
[section 308](docs/MASTER_PLAN.md#308-m2-t1-product-report-to-review-api-sequence-tested-offline-2026-11-11),
and [section 309](docs/MASTER_PLAN.md#309-m2-t1-real-productrunner-review-api-closure-and-moved-head-refusal-tested-offline-2026-11-11).
The standalone cancellation intent store is
separate from fixture storage and does not claim cancellation completion. The pure resume request envelope,
standalone SQLite resume store, v3 fixed-resource
binding, queue-only resume and cancellation routes, and isolated ProductRunner delivery/reconciliation facades are
implemented offline. See the
[Task resume storage protocol](docs/PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md),
[MASTER_PLAN section 243](docs/MASTER_PLAN.md#243-m2-t1-owner-loop-delivery-and-pristine-recovery-2026-11-09),
[section 244](docs/MASTER_PLAN.md#244-m2-t1-queue-only-product-submission-http-route-implemented-2026-11-09),
[section 245](docs/MASTER_PLAN.md#245-m2-t1-explicit-existing-resource-product-api-launcher-composition-2026-11-09),
[section 246](docs/MASTER_PLAN.md#246-m2-t1-bounded-product-task-list-api-implemented-2026-11-09),
[section 247](docs/MASTER_PLAN.md#247-m2-t1-read-only-product-task-detail-api-implemented-2026-11-09),
[section 248](docs/MASTER_PLAN.md#248-m2-t1-verified-product-task-artifact-byte-api-implemented-2026-11-09),
[section 249](docs/MASTER_PLAN.md#249-m2-t1-task-resume-storage-and-delivery-protocol-accepted-offline-2026-11-09),
and [section 250](docs/MASTER_PLAN.md#250-m2-t1-pure-product-task-resume-request-envelope-implemented-2026-11-09),
[section 251](docs/MASTER_PLAN.md#251-m2-t1-standalone-sqlite-task-resume-store-implemented-2026-11-09),
[section 252](docs/MASTER_PLAN.md#252-m2-t1-task-resume-store-bound-to-product-runtime-resources-v3-2026-11-09),
[section 253](docs/MASTER_PLAN.md#253-m2-t1-product-task-resume-request-api-implemented-offline-2026-11-09),
and [section 254](docs/MASTER_PLAN.md#254-m2-t1-productrunner-task-resume-facade-implemented-offline-2026-11-10).
The user approved Reviewer/Tester
definition v1 in [docs/roles/reviewer-tester.md](docs/roles/reviewer-tester.md); its passive source
is independently reviewed but has no catalog entry or active permissions. The bounded
Developer -> Reviewer/Tester workflow contract passed independent review and was approved by the
user on 2026-11-10. Its three-verdict limit and return to user review after exhaustion are accepted;
implementation remains pending W2 dependencies. See the [W2 workflow contract](docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md) and [MASTER_PLAN section 260](docs/MASTER_PLAN.md#260-m2-w2-bounded-reviewer-workflow-contract-approved-offline-2026-11-10).
M2 remains in progress. The partial M2-U1 browser pass fixed keyboard focus loss on mobile route
changes and asynchronous Product page renders. Full accessibility, responsive, integrated workflow,
account UI, and M2 acceptance remain open; see [MASTER_PLAN section 316](docs/MASTER_PLAN.md#316-m2-u1-mobile-route-focus-retained-through-async-renders-2026-11-12).

M2 work resumed on 2026-11-06. ProductRunner has accepted bounded TaskStore page reconciliation and locked quota-wait visits. If no eligible profile remains, observer errors and UNKNOWN readings produce `OBSERVATION_FAILED` without a quota-wait write. Recovery-only and generation-scoped dispatch handoff seams are independently accepted offline. The Product Runtime owner/scheduler design, immutable control-mode protocol and detached-process resource/binding protocol are accepted. The strict offline manifest loader, existing-store factory, fake-only per-Project runner bindings, shared generation send/STOP fence, control-only command service, child START handshake, in-process owner loop, fixed fake-only child process entrypoint, and fixed parent process controller are implemented. The fixed-resource provenance implementation is independently accepted: the parent binds a canonical digest of all fixed Product resources into child startup using metadata-only reads, and the child compares the digest with opened resources before CLAIM_START. Digest persistence is Product-only, and EMPTY_OWNER_ONLY/FIXTURE_DISPATCH payload bytes remain unchanged. Product Task workspace identity is independently accepted: `WorkspaceManager` binds worktree/repository directory and Git-directory identities, checks both Git locators, and Product recovery validates the binding even when it would otherwise return READY. The offline abandoned-generation coordinator now requires a trusted Product execution basis and validates any retained generation capsule before recovery writes or Task scans. New fixed Product owners retain `FIXED_FAKE_V1`, including when provider settings are absent; legacy owners without the marker remain fenced. The no-provider proof also requires each interrupted invocation's durable request identity and Attempt lineage to match the fixed fake adapter before Task mutation. Foreign or unknown invocations remain unresolved; the basis grants no Codex or systemd authority and does not resolve unknown external-action outcomes. Typed Task/Attempt boundary binding for existing process-bound owners is independently reviewed and accepted offline; fixed-child Codex launch wiring, end-to-end restart acceptance, live execution and M2 exit remain open. Startup remains `FIXED_FAKE_V1`. See [MASTER_PLAN sections 155 and 161](docs/MASTER_PLAN.md#161-m2-typed-taskattempt-process-boundary-binding-implemented-offline-2026-11-07).

The durable Product owner contract also accepts `CODEX_PROCESS_BOUND_V1`, which requires a retained
RecoveryCapsuleV2 digest and must be preserved exactly during abandoned-generation recovery. Current
startup still selects only `FIXED_FAKE_V1`. Existing process-bound owners now pass through the
profile coordinator and an exact typed Task/Attempt resolver bound to the current-pass journal
records before Project recovery. This does not select Codex at startup or authorize provider
execution or external actions; fixed-child launch wiring and end-to-end Codex Task restart remain
open. The fixed-child selection and composition design for M2-P2 was independently approved offline
by Sol on 2026-11-07 with no blocking findings. P2a is accepted offline: ordinary Product START
pins `FIXED_FAKE_V1` across durable control, parent launch binding, child validation, and ClaimStart.
Its focused suite passed 232 tests, and two additional refusal regressions passed. Overall P2
composition is incomplete. The P2b active-generation Task/quota gate contract, standalone P2b-1
gate primitive, and P2b-2 owner-task mediation contract are accepted offline after independent Sol
review. P2b-2 amends bounded admission through launcher join, exact-unit observation and `OBSERVED`
readback, and its protocol-task ownership clarification is accepted. The standalone journaled
launcher now verifies the exact `OBSERVED` append acknowledgement and durable readback, including
identity, sequence, kind, payload, digest and timestamp. `ProfileLock` also has an acquisition-backed
duplicate capability that revalidates the active flock, open-file description and pinned path;
unsupported OFD queries fail closed and retain the lock. These launch and lock primitives do not
provide Product admission. The narrow P2b-2a external AppServer session slice and
P2b-2f exact session-join receipt boundary are implemented and accepted offline: one restricted
stream container belongs to one session, and its opaque receipt is issued only after the session's
private protocol tasks join. The owner resolution port requires this receipt; the future coordinator
must match it to the exact retained streams. This does not prove process termination or scope
emptiness. The parent-owned supervisor scaffold is implemented and accepted offline: it binds
resolution to its owner task, exact launch request, and joined-session receipt; retains the Process
and profile-lock duplicate; and joins bounded cancellation/cleanup waiters. A standalone bounded
owner-task request-pump primitive is also implemented and accepted offline; it is not integrated
with ProductRunner or the supervisor. The supervisor retains an internal `UNRESOLVED` result
because active Product cleanup authority, exact-unit stop, and fresh cgroup emptiness evidence are
not wired; it sends no child-facing terminal reply in that state. The active-owner cleanup
authority design is independently accepted offline, but implementation remains open.
ProductRunner now provides an independently accepted task-affine Task-lock identity capability; it
grants no process cleanup authority and remains a prerequisite for the active-owner guard. See
[MASTER_PLAN section 177](docs/MASTER_PLAN.md#177-m2-p2b-2j-scoped-product-task-lock-capability-implemented-and-accepted-offline-2026-11-08).
P2b-2k is independently accepted offline: fake-only Task and due quota visits co-hold the
generation-scoped process-use lease with the exact Task lock. STOP and recovery fences close new
lease admission while the owner loop drains already admitted work. This adds no active cleanup
authority. The task-lock/lease recovery gate for `ProductRunner.recover()` and
`reconcile_attempt()` is independently accepted offline: typed boundary resolution occurs outside
admission, then fresh proof/journal validation and dependent writes are arbitrated against STOP
inside admission. Cancellation during those writes is deferred in the owning task until the
admitted phase settles; write failures remain visible. This does not provide active cleanup
authority. Task-side owner-mediated Codex adapter support is implemented and accepted offline:
the adapter can request parent-owned launch and resolve only after the external session joins. It
does not wire Product Runtime generation composition or process-bound START selection. Exact
Project/profile pin selection and owner-mediated quota observation are accepted separately in P2b-2r
and P2b-2s. P3 installed-child recovery acceptance, S1/S2 and live systemd/provider/account/model/paid
gates remain open. Independent review reproduced and approved the cancellation cleanup boundary; see
[M2-P2b-2q evidence](docs/MASTER_PLAN.md#193-m2-p2b-2q-cancelled-child-lock-classification-accepted-offline-2026-11-08).
M2-P2b-2n adds a ProductRunner owner-operation coordinator seam for configured offline owners:
Task invocation and quota observation identities are bound to the enclosing Task visit, typed
launch/OBSERVED evidence is checked under bounded admission, and unresolved cleanup keeps the
owner task, Task lock and generation lease pending. A regression verifies an incompatible quota
observer is refused without being invoked. The child gets a request-only channel in a fresh
context; owner pins and Task/lease capabilities are not copied into the child context. Request and
held profile-lock pins are checked before any launch callback; closed admission and pre-handler
cancellation do not launch or strand the lease. M2-P2b-2n is accepted offline after independent
Sol review on 2026-11-08; see [MASTER_PLAN section 183](docs/MASTER_PLAN.md#183-m2-p2b-2n-productrunner-owner-operation-coordinator-accepted-offline-2026-11-08).
M2-P2b-2o adds a private owner coordinator guard and active-only exact-unit stop path. The guard
requires the retained resolution request and exact external-session join receipt; its
generation-owned source revalidates owner/process, phase, resource/provider/settings/capsule pins,
Task lock/lease and current journal evidence. The stop path acquires its own capsule-pinned live
manager anchor and revalidates it and the exact OBSERVED unit around the stop attempt. Uncertainty
retains the binding, lease, locks and anchor; a source-backed callback cannot send terminal
RESOLVED without the 2p scope proof. `RecoveryStopGuard` remains recovery-only. This is accepted
offline after independent Sol review. `ProductRuntimeGeneration` remains `FIXED_FAKE_V1` and does
not expose Codex process-use operations; startup tests assert its runners hold no coordinator.
M2-P2b-2r is accepted offline after independent Sol review on 2026-11-08: owner operations can
select immutable pins by exact Project/profile membership while retaining the existing single-pin
API. ProductRuntimeGeneration, START and live process-use wiring remain open; see
[MASTER_PLAN section 194](docs/MASTER_PLAN.md#194-m2-p2b-profile-specific-owner-pins-accepted-offline-2026-11-08).
M2-P2b-2s is accepted offline after independent Sol review on 2026-11-08: the Codex quota
observer accepts the owner port and exact observation ID, uses only owner-returned external streams,
and resolves through the coordinator while retaining the profile lock. The standalone scoped quota
observer is used only when both owner arguments are absent. ProductRuntime wiring and live process
use remain open. See [MASTER_PLAN section 195](docs/MASTER_PLAN.md#195-m2-p2b-2s-owner-mediated-codex-quota-observation-accepted-offline-2026-11-08).
The private ProductRuntimeGeneration composition seam for offline fake tests is accepted. It derives
Codex adapter/quota settings from opened Product resources, validates exact process-bound owner and
Project/profile pins before runner binding, and retains the concrete generation proof source.
Injected boundary callbacks cannot return positive emptiness proof; injected RESOLVED replies cannot
release a Task/profile lock or generation lease without the concrete scope proof. Ordinary startup,
controller and commands remain FIXED_FAKE_V1. This seam does not establish successful active cleanup,
installed-child recovery, process-bound START, or live execution. See [M2-P2b-2t](docs/M2_DELIVERY_PLAN.md#m2-p2b-2t-add-a-private-offline-productruntimegeneration-test-composition-seam)
and [MASTER_PLAN section 196](docs/MASTER_PLAN.md#196-m2-p2b-2t-private-generation-composition-test-seam-accepted-offline-2026-11-08).
A focused offline integration probe now runs one Task through a generation-built ProductRunner and
its owner coordinator using an instrumented test adapter, synthetic `OBSERVED` evidence, and inert
streams. It verifies the correlated launch/resolution route and that unresolved state retains the
Task/profile locks and generation lease. It does not call `CodexAppServerAdapter.execute` or prove
boundary emptiness, cleanup, host containment, or process-bound START. See [M2-P2b-2u](docs/M2_DELIVERY_PLAN.md#m2-p2b-2u-exercise-one-generation-task-through-the-owner-coordinator-offline)
and [MASTER_PLAN section 207](docs/MASTER_PLAN.md#207-m2-p2b-2u-generation-task-coordinator-route-accepted-offline-2026-11-08).
A separate M2-P2b-2v test now runs the generation-derived `CodexAppServerAdapter.execute` through
the same owner coordinator against only the repository fake AppServer. It verifies the correlated
FINISH request and joined-session receipt, then confirms unresolved settlement retains the
Task/profile locks and generation lease. The fake processes are bounded and cleaned up. This does
not prove successful cleanup, boundary emptiness, host containment or process-bound START; ordinary
Product startup remains `FIXED_FAKE_V1`. No real provider or systemd process, live model turn, account
action, paid operation or external write ran; the fixture simulates the provider turn locally. See
[M2-P2b-2v](docs/M2_DELIVERY_PLAN.md#m2-p2b-2v-exercise-the-generation-derived-codex-task-adapter-offline)
and [MASTER_PLAN section 208](docs/MASTER_PLAN.md#208-m2-p2b-2v-generation-derived-codex-task-adapter-accepted-offline-2026-11-08).
Focused M2-R1 offline evidence covers missing/unreadable wait-index retry, owner-driven profile
switch after quota exhaustion, and installed-wheel due-quota waits. In the switch case, a distinct
account/profile continues from the retained Task workspace checkpoint and completes before STOP. In
the wait cases, a lost wait index triggers a fresh available-quota observation before dispatch; a
quota-read error records a future retry without an Attempt; a due visit refreshes the wait without a
new Attempt or process-use record after the only profile is disabled, its Role is revoked, or its
revision drifts from the Task snapshot. A cancellation queued as the wait becomes due closes the
Task and Run without new Step, Attempt, invocation or process-use records; the owner removes the wait
and drains STOP. The exact wrapper modes are private test-only. These are partial R1 cases; the full
crash/restart, other quota-observation error variants, broader duplicate-bucket, eligibility,
revocation/pin-change and recovery cases remain open, as does M2. The quota contract sets no age
threshold for returned observations; this reset-hint case proves a fresh read, not rejection of an
old observed_at timestamp. See [MASTER_PLAN section 408](docs/MASTER_PLAN.md#408-installed-wheel-owner-cancels-a-due-quota-wait-task-2026-11-28). The earlier focused runner and
Runtime suites passed 360 tests. On 2026-11-10 the offline composition module passed 12 tests; the
installed-wheel profile-switch and due-wait owner regressions passed 1 test each. See
[MASTER_PLAN section 266](docs/MASTER_PLAN.md#266-m2-r1-installed-wheel-fake-owner-quota-profile-switch-offline-2026-11-10)
and [section 267](docs/MASTER_PLAN.md#267-m2-r1-due-quota-wait-rechecked-by-installed-fake-owner-offline-2026-11-10),
[M2-R1](docs/M2_DELIVERY_PLAN.md#m2-r1-integrate-automatic-continuation-wait-and-profile-switch),
and the [quota-wait protocol](docs/QUOTA_WAIT_RECONCILIATION_PROTOCOL.md).
M2-P2b-2p adds exact unit and cgroup subtree emptiness proof, retained process/session/output
settlement, and proof-gated terminal resolution. The owner validates two exact unit observations
around a complete cgroup snapshot, revalidates the manager anchor and owner evidence, drains
stdout/stderr to EOF, and rechecks authority after output finalization before releasing the parent
profile-lock duplicate or manager anchor. Timeout, cancellation or changed phase withholds the
reply and retains unresolved ownership. This is accepted offline after independent Sol review.
The full touched suite passed 184 tests; the exact review order passed 87 tests. Scoped Ruff,
format, mypy, diff and ASCII checks passed. The [2p acceptance](docs/MASTER_PLAN.md#185-m2-p2b-2p-exact-scope-empty-proof-and-terminal-resolution-accepted-offline-2026-11-08)
records evidence. `ProductRuntimeGeneration` remains `FIXED_FAKE_V1` and does not expose Codex
process-use operations. P3a now permits a fresh fixed-fake recovery child only after exact
inspection reports the retained process ABSENT or DIFFERENT_IDENTITY and the owner lock AVAILABLE.
Its source-external wheel smoke uses the supported controller path to recover a killed generation
1 child and claim generation 2 while checking durable Task, Run and workspace facts. Independent
offline review approved this bounded gate on 2026-11-08. This does not close full P3 or enable
process-bound START selection, Codex dispatch, live systemd/provider, account, model or paid
behavior. M2 remains in progress. See [P3a evidence](docs/MASTER_PLAN.md#186-m2-p3a-abandoned-owner-relaunch-and-installed-wheel-smoke-accepted-offline-2026-11-08).
The P3 partial-proof restart is an accepted offline slice: the installed-wheel fake fixture records
an UNKNOWN Attempt revision during page-1 recovery before a later-page receipt error fences the
scan. Automatic reconciliation later leaves the current Attempt FAILED. The retry preserves that
Run history, pending START, Task and workspace facts; after repair the child completes recovery and
claims the next generation. Independent review approved the slice on 2026-11-08.
This does not close full P3; cancellation and broader STOP/drain requirements, the remaining crash
matrix, unknown-effect parking, UNVERIFIED host handling, and broader containment remain open. See
[P3b evidence](docs/MASTER_PLAN.md#188-m2-p3b-partial-proof-restart-accepted-offline-2026-11-08).
A bounded P3c slice now exercises STOP drain in the installed fixed-fake child: while a terminal
FAILED Run's Task closure is held behind a parent SQLite write transaction, STOP remains pending
with the owner STOPPING and the child, Task lock and Runtime lock retained. After the transaction
is released, the child closes the Task, confirms STOPPED, exits and releases the Runtime lock. The
fixture has zero Attempts and provider invocations. A synthetic pending START is rejected by the
private launch gate during STOPPING; public START registration is not exercised. Independent
read-only review approved this test-only evidence on 2026-11-08. Full P3, including cancellation,
containment and the remaining crash matrix, remains open. See [P3c evidence](docs/MASTER_PLAN.md#200-m2-p3c-installed-fixed-fake-stop-drains-terminal-run-task-closure-2026-11-08).
Another bounded P3d crash slice kills the installed generation-1 child while STOP is durably
PENDING and the owner is STOPPING during a blocked Task closure. Before recovery, the old STOP is
still PENDING, process observation is ABSENT, the owner lock is AVAILABLE, and the Task remains
RUNNING without closure. A fresh START recovers generation 2 and changes the old STOP to UNKNOWN;
the FAILED Run remains without Attempts or invocations. Generation 2 then reaches STOPPED and
releases the owner lock. The test makes no claim about Task state after restart. Independent review
approved this bounded evidence on 2026-11-08. Full P3 remains open. See [P3d evidence](docs/MASTER_PLAN.md#202-m2-p3d-installed-child-death-during-pending-stop-accepted-offline-2026-11-08).
A P3e installed-wheel extension holds a second parent-owned Runtime lock after the generation-1
child dies. The same public generation-2 START remains PENDING, reports no child launch, observes
the process ABSENT and lock CONTENDED, and leaves the old STOP PENDING. After releasing the lock,
that START recovers generation 2 and the old STOP becomes UNKNOWN. Independent review approved the
bounded gate on 2026-11-08. This does not prove an inherited descriptor or process-tree containment;
the full P3 crash matrix remains open. See [P3e evidence](docs/MASTER_PLAN.md#203-m2-p3e-delayed-owner-lock-recovery-gate-accepted-offline-2026-11-08).
P3f also injects a typed UNKNOWN process observation into the installed-wheel parent controller
after generation 1 dies. The same generation-2 START remains PENDING without launching a child;
generation 1 stays STOPPING and the old STOP stays PENDING while the owner lock is AVAILABLE. The
test restores the real observer before continuing the P3e lock gate and recovery. Independent
review approved this injected-observation gate on 2026-11-08; it does not establish an actual host
observation failure. The full P3 matrix remains open. See [P3f evidence](docs/MASTER_PLAN.md#204-m2-p3f-unknown-process-observation-refusal-accepted-offline-2026-11-08).
P3g injects an UNKNOWN owner-lock observation while the dead generation-1 process remains
ABSENT. The same generation-2 START stays PENDING without launching a child; generation 1 remains
STOPPING and the old STOP remains PENDING. The fixture restores the real lock observer before
continuing the parent-held lock gate and recovery. Independent review approved this injected gate
on 2026-11-08. It does not establish a real host lock failure. See [P3g evidence](docs/MASTER_PLAN.md#205-m2-p3g-unknown-owner-lock-observation-refusal-accepted-offline-2026-11-08).
P3h preserves the handled installed-wheel bootstrap-failure check and adds a hard-exit case at
READY after durable ClaimStart. It verifies generation-1 STARTING state and the original START
reference before `os._exit(86)`, then confirms the process is absent, the owner lock is released and
a public controller START recovers generation 2 while preserving the parked Task, Run and
workspace facts. Independent review approved this bounded crash-point evidence on 2026-11-08. It
does not establish process-tree containment or the full P3 crash matrix. See [P3h evidence](docs/MASTER_PLAN.md#206-m2-p3h-installed-child-recovers-after-claimstart-before-ready-failure-2026-11-08).
P3i extends the installed-wheel fixed-fake fixture with a hard exit immediately before durable
ClaimStart. The original START remains PENDING at generation 0 with no owner; retrying the same
command reaches generation 1 and STOPPED without changing Task, Run or workspace facts or creating
Attempts/provider invocations. Its focused check passed on 2026-11-08; independent review approved
the diff and assertions, while its own rerun could not complete. This does not establish Codex
process-scope, systemd, process-tree containment, cancellation or full P3 acceptance; the fixture
has no provider-runtime settings and does not test V2 capsule retention. See [P3i evidence](docs/MASTER_PLAN.md#209-m2-p3i-hard-exit-before-claimstart-and-same-command-retry-implemented-offline-2026-11-08).
P3j adds a hard exit at the installed parent controller's launch boundary after the exact START is
PENDING and before child spawn. A marker verifies the exit point; retrying the same command reaches
generation 1 and STOPPED without changing Task, Run or workspace facts or creating Attempts or
provider invocations. The 2026-11-09 sandboxed repeat timed out after 120 seconds in the broader
installed smoke, also reproduced on unchanged `develop`; the timed-out fixture remained at
generation 0 with the first START PENDING and no owner. Outside the sandbox, the focused smoke
passed 1 test and the full touched module passed 18 tests on 2026-11-09. The sandbox-specific
timeout cause remains unestablished. This does not establish systemd scopes, process-tree
containment, cancellation or full P3 acceptance. See [P3j evidence](docs/MASTER_PLAN.md#210-m2-p3j-parent-crash-after-start-intent-before-child-spawn-implemented-offline-2026-11-08).
P3k adds an installed-wheel hard exit before START intent registration and retries the exact same
command, reaching generation 1 RUNNING after proving generation 0, no command/owner and an
available owner lock at the crash point. This isolated case creates no Task or Run and force-kills
its disposable child after the RUNNING assertion; it does not prove STOP/drain or Task preservation.
The focused smoke passed 1 test and the full touched module passed 18 tests on 2026-11-09. See
[P3k evidence](docs/MASTER_PLAN.md#211-m2-p3k-parent-crash-before-start-intent-and-same-command-retry-implemented-offline-2026-11-09).
P3 now has installed-wheel recovery regressions for failures on the first and second
`SQLiteTaskStore.list_project_tasks` calls. The second-page case first reads all 128 rows and a
non-null cursor; it covers both empty history and a settled fake Attempt/Invocation on page one.
Recovery preserves the populated history but takes its no-open-Attempt fast path without reading the
Invocation. The cases leave the owner `RECOVERY_REQUIRED`, process absent and lock available, with a
pending START and unchanged Task/Run and SQLite databases. They do not cover failure after partial
recovery proof. See [section 297](docs/MASTER_PLAN.md#297-m2-p3-task-page-failure-preserves-populated-history-2026-11-11).
P3 also has an installed process-bound owner regression that commits one `PROVEN_EMPTY` event and
loses its acknowledgement. The exact pending START retry recognizes the durable event, records the
second proof once, reaches generation 3, and stops cleanly. This injects an exception after commit;
it does not cover abrupt termination inside the append or actual systemd/cgroup behavior. See
[section 298](docs/MASTER_PLAN.md#298-m2-p3-installed-owner-retries-lost-proof-ack-2026-11-11).
The same installed-wheel regression now also kills the recovery child with exit code 73 after the
SQLite append returns but before the recovery coordinator receives its acknowledgement. Readback
finds one committed proof and one `OBSERVED`-only record; retrying the exact START writes the second
proof once and stops cleanly. This does not simulate termination inside an open SQLite transaction
or establish real systemd/cgroup behavior. See [section 300](docs/MASTER_PLAN.md#300-m2-p3-installed-owner-recovers-after-proof-commit-child-exit-2026-11-11).
The same test now also exits recovery with code 72 after proof construction and entry into the
append wrapper, but before the SQLite append is called. Both process-use records remain
`OBSERVED`-only at that point; the same START retry writes one proof per record and stops cleanly.
This covers a crash before append starts, not death inside a transaction. See [section 301](docs/MASTER_PLAN.md#301-m2-p3-installed-owner-retries-before-proof-append-child-exit-2026-11-11).
The new `txn_exit` mode kills the installed child after the real `PROVEN_EMPTY` insert and reread,
while the SQLite transaction is open and before commit. Parent readback confirms the proof rolled
back; exact START retry writes one proof per process use, preserves Task/Run/Invocation facts, reaches
generation 3 and STOPs cleanly. This is not power-loss or real systemd/cgroup evidence; full P3
remains open. See [section 310](docs/MASTER_PLAN.md#310-m2-p3-proof-append-transaction-interior-crash-recovered-offline-2026-11-11).

The installed-wheel recovery test also covers a live fake Task unit whose durable launch intent
exists but whose `OBSERVED` event append has not started: the child exits after confirming the exact
unit identity, PID, start ticks and capsule digest. Recovery stops that exact unit and records
`INTENT_TO_PROVEN_EMPTY`; a second child exit after generation 2 is marked recovery-only leaves the
same START pending, and retry reaches generation 3 without further Task/Run/Invocation changes or
duplicate process-use records. The interrupted Attempt is retained as `FAILED` with its
invocation key and plan. This is offline fake evidence, not real systemd/cgroup or live-provider
evidence; full P3 remains open. See [section 311](docs/MASTER_PLAN.md#311-m2-p3-recovers-live-unit-with-intent-only-process-use-record-2026-11-11).

An additional installed-wheel exact-stop regression injects one failure before the exact-unit stopper
delegates. The failed recovery preserves generation 2 as `RECOVERY_REQUIRED`, the same pending START,
available owner lock and `OBSERVED`-only process-use records. Retrying that START uses the marker-bound
process-use/unit identity, proves the exact TaskAttempt unit empty once, reaches generation 3 and
stops cleanly. This is offline fake evidence, not real systemd/cgroup evidence; full P3 remains open.
See [section 299](docs/MASTER_PLAN.md#299-m2-p3-installed-owner-retries-failed-exact-unit-stop-2026-11-11).
The exact-stop regression now also exits the recovery child with code 74 after the fake exact stopper
returns and the retained TaskAttempt PID/start identity is absent, but before recovery receives the
stop acknowledgement. The same START remains PENDING with generation 2 `RECOVERY_REQUIRED` and
`OBSERVED`-only process-use records. Retry recognizes the stopped unit without a second stop call,
records one proof per process use, reaches generation 3, and STOPs cleanly. The fixture orders the
TaskAttempt before the quota observation because its fake subtree check is profile-wide. Focused and
independent checks passed; this remains offline fake evidence, not real systemd/cgroup behavior.
Full P3 remains open. See [section 302](docs/MASTER_PLAN.md#302-m2-p3-installed-owner-recovers-after-task-stop-child-exit-2026-11-11).
The lost-proof-ack regression now also exits with code 75 after the second and final `PROVEN_EMPTY`
append has returned, when both proofs are durable but recovery has not consumed the result. The same
START remains pending; retry reuses both proofs without duplicates, reaches generation 3 and STOPs
cleanly, while Task/Run/Invocation facts remain unchanged. This is offline fake evidence and does not
simulate death inside a SQLite transaction or real systemd/cgroup behavior. Full P3 remains open. See
[section 303](docs/MASTER_PLAN.md#303-m2-p3-installed-owner-recovers-after-final-proof-child-exit-2026-11-11).
The active-Task recovery test now also exits with code 76 after the exact process proof is accepted
and before the original interrupted Attempt is written as `UNKNOWN`. The proof records are durable,
while Task/Run/Invocation remain unchanged at the crash point. Retrying the same START reconciles the
original Attempt as `FAILED` with `RUNNER` authority and `UNKNOWN` effects, retaining its invocation
identity and checkpoint evidence. This action-free fake case does not assert a total Attempt or turn
count and does not establish real systemd/cgroup behavior. Full P3 remains open. See [section
304](docs/MASTER_PLAN.md#304-m2-p3-installed-owner-recovers-before-unknown-attempt-write-2026-11-11).
An integrated owner test now also exits with code 78 after the original `UNKNOWN` Attempt is durably
stored in Run but before Step/Task projection. Task and Invocation remain unchanged at that crash
point; retry completes the original Attempt's `RUNNER` reconciliation with `UNKNOWN` effects and
checkpoint evidence, without duplicating process proofs. It inspects the original Attempt lineage
and makes no claim about total later Attempts or turns. This is offline fake evidence; full P3 and
real systemd/cgroup behavior remain open. See [section
305](docs/MASTER_PLAN.md#305-m2-p3-installed-owner-recovers-after-unknown-projection-child-exit-2026-11-11).

The installed-wheel active-Task recovery test now also exits with code 79 after generation 2 is
durably FAILED with `recovery_only=true`, but before the pending retry START reaches ClaimStart.
After the exit, generation 2 and the PENDING command remain, with the owner process absent and lock
available; both process-use proofs and the original Attempt reconciliation are retained. The retry
child records a fresh old-process observation, revalidates the already-proven process-use records,
completes a safe Task/Project scan, and validates the held owner lock before delegating ClaimStart.
The same command reaches generation 3 and STOPs cleanly without duplicate proofs or reconciliation.
This is offline fake installed-wheel evidence, not live-provider or real systemd/cgroup evidence;
full P3 remains open. See [section
306](docs/MASTER_PLAN.md#306-m2-p3-installed-owner-retries-completed-recovery-before-claim-child-exit-2026-11-11).
Startup remains `FIXED_FAKE_V1`, Codex dispatch is unavailable, and M2-S1/S2
and live gates remain closed. The [M2-S1 evidence inventory](docs/M2_LIVE_ADMISSION.md) separates
offline controls from the dated 2026-11-04 live record and lists current-path gaps; it does not
establish live admission safety or close S1. S1a now checks present `auth.json` metadata without
reading bytes, binds the open root/profile/Codex directories to their current paths, and rechecks
identity before adapter/quota process launch. Independent offline review approved this slice on
2026-11-08, including replacement probes for root, profile and Codex paths with auth present and
absent. Current official Codex authentication docs confirm file storage under `CODEX_HOME` and
describe `codex login status` as reporting the active method; they do not establish remote session
validity or billing. This source check does not change S1 status; see the [credential protocol
source check](docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md#current-upstream-documentation-check).
S1a does not establish authentication or eligibility; see [S1a evidence](docs/MASTER_PLAN.md#187-m2-s1a-codex-auth-file-metadata-preflight-accepted-offline-2026-11-08).
Full-repository mypy now passes on 269 source files after the `AppServerClient` close-result typing
fix; see [MASTER_PLAN section 179](docs/MASTER_PLAN.md#179-m2-full-repository-mypy-restored-after-appserverclient-annotation-fix-2026-11-08).
The related fake-server client, adapter and quota suites passed 364 tests; the S1a profile-home,
adapter and quota suites passed 372 tests. The full repository test suite has not been run. See
[MASTER_PLAN section 181](docs/MASTER_PLAN.md#181-m2-p2b-2l-product-recovery-gated-by-generation-lease-implemented-and-accepted-offline-2026-11-08), [section 178](docs/MASTER_PLAN.md#178-m2-p2b-2k-generation-lease-and-task-lock-co-held-implemented-and-accepted-offline-2026-11-08) and [M2
delivery plan](docs/M2_DELIVERY_PLAN.md#m2-p2-compose-one-pinned-provider-boundary-through-the-fixed-child), [MASTER_PLAN section 162](docs/MASTER_PLAN.md#162-m2-product-start-execution-basis-bound-across-parent-and-child-2026-11-07), [section 163](docs/MASTER_PLAN.md#163-m2-p2b-active-generation-process-use-gate-contract-accepted-offline-2026-11-07), [section 164](docs/MASTER_PLAN.md#164-m2-p2b-1-standalone-process-use-gate-implemented-and-accepted-offline-2026-11-07), [section 165](docs/MASTER_PLAN.md#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07), [section 166](docs/MASTER_PLAN.md#166-m2-p2b-2a-external-appserver-session-boundary-implemented-and-accepted-offline-2026-11-07), [section 167](docs/MASTER_PLAN.md#167-m2-p2b-2-protocol-task-ownership-clarification-accepted-offline-2026-11-07), [section 168](docs/MASTER_PLAN.md#168-m2-p2b-2b-exact-observed-append-and-readback-implemented-and-accepted-offline-2026-11-07), [section 169](docs/MASTER_PLAN.md#169-m2-p2b-2c-acquisition-backed-profilelock-duplication-implemented-and-accepted-offline-2026-11-07), the [accepted P2 design](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2-fixed-child-composition-and-selection-design), the [accepted P2b gate contract](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-active-generation-process-use-gate), the [accepted P2b-2 mediation contract](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-m2-p2b-2-owner-task-admission-mediation), and the [Codex app-server client](docs/CODEX_APP_SERVER_CLIENT.md).

The standalone P2b-2d owner request boundary, P2b-2f joined-session receipt boundary, and P2b-2h
owner-task request-pump primitive are independently accepted offline. The request boundary defines
immutable, disjoint Task and quota launch request values, binds current Product generation identity
and launch pins, and exposes placement through exact restricted stream wrappers. Child finish/abort
requests and parent terminal
replies are separate values; resolution also requires a receipt tied to the exact joined session and
stream container. The pump services one tracked child inside the owner task, but does not create or
stop provider processes, prove scope emptiness, or supply live cleanup authority. Its child-facing
terminal reply is RESOLVED-only and is allowed only after proven cleanup. Unresolved cleanup leaves
the child waiting during normal operation; cancellation drains and joins it without a terminal
acknowledgment. A future Product coordinator must retain its Task lock and generation lease until
recovery permits release; the pump itself owns no lease. The parent-owned supervisor scaffold
remains fail-closed pending exact live cleanup authority and emptiness evidence.
Historical P2b status at 2026-11-08: ProductRunner/Codex wiring, Task/quota dispatch, STOP/recovery, and Codex startup selection remained open at that point; later live path evidence is recorded in MASTER_PLAN sections 371-377. Startup remains `FIXED_FAKE_V1`; see [MASTER_PLAN section 170](docs/MASTER_PLAN.md#170-m2-p2b-2d-typed-owner-process-use-request-boundary-implemented-and-accepted-offline-2026-11-07), [section 172](docs/MASTER_PLAN.md#172-m2-p2b-2f-exact-external-session-join-receipt-implemented-and-accepted-offline-2026-11-08), [section 173](docs/MASTER_PLAN.md#173-m2-p2b-2g-parent-owned-supervisor-scaffold-implemented-and-accepted-offline-2026-11-08), [section 174](docs/MASTER_PLAN.md#174-m2-p2b-2h-owner-task-process-use-pump-implemented-and-accepted-offline-2026-11-08), [section 175](docs/MASTER_PLAN.md#175-m2-p2b-terminal-cleanup-replies-require-resolved-only-proof-2026-11-08), and [section 176](docs/MASTER_PLAN.md#176-m2-p2b-2i-active-owner-process-cleanup-authority-design-accepted-offline-2026-11-08).

The P2b-2e lock bridge passes the child's witnessed `ProfileLock` separately from the immutable
launch request. The owner validates it against supplied verified capsule pins and creates a
parent-owned duplicate; the bridge does not source the retained capsule or keep the child's original
through cancellation or terminal reply. Exact live scope cleanup and ProductRunner/Codex lifecycle
integration remain open. See [MASTER_PLAN section 171](docs/MASTER_PLAN.md#171-m2-p2b-2e-owner-profile-lock-capability-bridge-implemented-and-accepted-offline-2026-11-07)
and the [accepted coordinator contract](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md#accepted-owner-task-coordinator-contract).

Historical status at 2026-11-12: the M1 fake-provider end-to-end milestone was accepted. M2 remained in progress at that time: the library path has Codex composition, recovery, quota waiting and profile switching foundations, plus existing-only Product START/STOP registration, the child START handshake, fake-only scheduling with STOP/drain confirmation, a fixed child process entrypoint, and a parent process controller. The accepted [Product Runtime process controller protocol](docs/PRODUCT_RUNTIME_PROCESS_CONTROLLER_PROTOCOL.md) governs the implementation. Existing process-bound owner recovery now binds Task/Attempt decisions to exact current-pass journal evidence, but fixed-child Codex launch wiring and end-to-end Codex Task restart acceptance remain open. Live process containment, live acceptance, account UI, and release-candidate review remain open. See [MASTER_PLAN section 123](docs/MASTER_PLAN.md#123-m2-product-runtime-parent-process-controller-implemented-2026-11-06), [section 161](docs/MASTER_PLAN.md#161-m2-typed-taskattempt-process-boundary-binding-implemented-offline-2026-11-07), [section 162](docs/MASTER_PLAN.md#162-m2-product-start-execution-basis-bound-across-parent-and-child-2026-11-07), [section 163](docs/MASTER_PLAN.md#163-m2-p2b-active-generation-process-use-gate-contract-accepted-offline-2026-11-07), [section 164](docs/MASTER_PLAN.md#164-m2-p2b-1-standalone-process-use-gate-implemented-and-accepted-offline-2026-11-07), [section 165](docs/MASTER_PLAN.md#165-m2-p2b-2-owner-task-admission-mediation-contract-accepted-offline-2026-11-07), and [section 166](docs/MASTER_PLAN.md#166-m2-p2b-2a-external-appserver-session-boundary-implemented-and-accepted-offline-2026-11-07).

The user-approved Developer v1 had an independently reviewed offline command/file control path. The locked tool checks, full offline suite and focused installed-wheel checks passed; evidence and limits are in [MASTER_PLAN section 106](docs/MASTER_PLAN.md) and the [control handoff](docs/DEVELOPER_CONTROL_HANDOFF.md). At that time Developer v1 was not active in the Harness product catalog and no live provider Task had been performed. Later activation and live use are recorded in [MASTER_PLAN sections 371-377](docs/MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25).

The offline D9 session-binding foundation is independently accepted: Product invocation-store format 3 adds a queryable provider session reference, Product resource opening explicitly migrates only an existing validated format-2 invocation store, and the Codex adapter durably binds a validated `thread/start` result before `turn/start`. This does not implement `thread/resume`; Developer-mediated resume remains denied, and M2-07/08 integration, real-provider owner integration, live checks, Reviewer/Tester workflow, account UI, release workflows and M2 exit remain open. No provider/model/account/live operation occurred. See [MASTER_PLAN section 129](docs/MASTER_PLAN.md#129-m2-d9-durable-codex-session-binding-foundation-implemented-and-accepted-2026-11-07).

The next offline D9 slice continues later same-profile Attempts from the last safe workspace checkpoint using a fresh `thread/start` on the pinned profile. The request includes bounded commits, the actual bounded diff against the workspace base, and the prior final Attempt message when available; inspection failures block registration and dispatch. `provider_session_ref` remains audit evidence, and native resume and cross-profile session-file copying remain unsupported. Focused offline checks cover continuation and the Codex fake server. Live execution and M2 exit remain open; see [MASTER_PLAN section 130](docs/MASTER_PLAN.md#130-m2-d9-checkpoint-continuation-implemented-offline-2026-11-07).

A standalone Codex scope-launch path can opt into a retained V2 capsule and process-use journal.
It records Task or quota intent before `systemd-run`, then appends the exact observed unit
after confirmed scope join. Journaled launches acquire only the profile lock, inventory existing
profile scopes read-only, and refuse to launch if any are present. Context-free standalone calls
retain their prior cleanup behavior. Product Runtime does not pass this launch context and remains
fixed-fake-only at startup. Existing process-bound owners receive a typed Task/Attempt resolver
after the profile recovery coordinator; the child still has no Codex launch composition, so
end-to-end Codex Task restart remains open. The accepted
[provider process-boundary design](docs/PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md)
requires a generation-pinned recovery capsule and exact durable scope-unit intents before any
Product Runtime provider scope launch. The isolated Codex capsule contract/capture, Product invocation-store v4
capsule retention, provider-neutral process-use journal API, and typed Codex Task/quota intent and
OBSERVED payload slices have passed independent review and are accepted. They cover canonical
bounded capsules, explicit v3-to-v4 migration, opaque journal payloads, append-only event
transitions, bounded generation pagination, and offline typed identity validation. The locator-bound
V2 intent/OBSERVED contracts and structural PROVEN_EMPTY payload are independently reviewed and
accepted. They bind the manager ControlGroup root physical identity and record absent, exact stopped,
or explicitly pruned stopped-unit snapshots. Cgroup pruning is accepted only with an independent
ABSENT subtree result. The contracts do not establish fresh OS observations or an empty process
boundary. The bounded offline exact-user-unit observer now runs only the v2 capsule-pinned
`busctl` snapshot and queries `GetUnit` plus explicit controlled `Properties.Get` calls inside a
manager anchor bound to the exact capsule digest; the observer itself does not provide Runtime
wiring or recovery authority. Product recovery composes a separate typed Task/Attempt resolver from
the journal after the profile coordinator. Fixed-child composition and end-to-end Codex Task restart
acceptance remain open. The observer
can now return a strictly verified exact `PRESENT_ACTIVE` identity candidate for `active/running`;
this remains read-only, cannot satisfy `PROVEN_EMPTY`, and enables no stop or recovery action. No
live bus query or provider execution is authorized. A standalone offline profile recovery
coordinator now pages and validates one generation's complete process-use histories, stops only
verified active exact units through a caller-supplied guard, observes the empty cgroup subtree,
then holds the exact profile lock through final per-record observations, full profile inventory,
and `PROVEN_EMPTY` appends. The caller must hold the Runtime recovery fence; this code grants no
Runtime authority. Recovery-only Product wiring now runs this coordinator for an existing
`CODEX_PROCESS_BOUND_V1` owner before Project scans and validates every generation journal page against
the retained capsule's profile set. A capsule profile with no record is recovered as empty, because
every launch journals its intent first; a stray unit in such a profile still blocks the next launch. New
ordinary startup claims still select only `FIXED_FAKE_V1`; provider dispatch, live recovery and M2
exit remain open. Product passes the exact typed resolver to Task reconciliation after every
profile coordinator succeeds; the resolver revalidates the owner fence, complete generation journal and full invocation
key, and proves a unique terminal Task intent returned by the current recovery pass, or, for an
Attempt from an earlier owner generation, its unique intent in that generation when the host has
rebooted since that generation's owner started (no process survives a reboot). An earlier
generation in the same boot still fences recovery. A Product
resolver test invokes that port with a mocked scan, while a separate test checks `_scan_projects`
routes the port into ProductRunner. Ordinary process-bound startup selection and end-to-end Codex
Task restart remain open. The process-bound private child candidate dispatched one fixed fake Task to
`WAITING_FOR_APPROVAL`; an installed-wheel probe outside the managed sandbox resolved active STOP,
exited with code 0, and released the owner lock. A second probe terminated that owner, recovered
generation 2 with `PROVEN_EMPTY` evidence for both Task and quota process-use records, then stopped
generation 2 with exit code 0 and an available lock. Full recovery-matrix and P2 acceptance remain
open. See [MASTER_PLAN sections 157, 160, 161 and
222](docs/MASTER_PLAN.md#222-m2-p2-offline-child-composition-implementation-in-progress).

The accepted [Product provider-runtime configuration design](docs/PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md)
now has a strict offline loader, separate ABSENT-or-SHA-256 parent-child launch binding, required
child argument, and per-handoff configuration revalidation. A changed or invalid setting durably
fences the generation, cancels and drains current work, and leaves recovery unresolved without
claiming STOPPED. This does not change the v1 Product manifest, create a Codex adapter, authorize
provider dispatch, or complete process-boundary recovery. Independent implementation review
passed; Product remains fake-only. Product startup now derives selected Codex profile membership
from read-only configuration/catalog records, captures a V2 capsule from the exact provider-runtime
observation, retains it in the immutable invocation store, and binds its digest into ClaimStart.
Missing settings keep the capsule digest absent; present settings without valid selected
membership fail before ClaimStart. Configuration and physical identities are revalidated before
the claim, and conflicts never overwrite an orphan. This does not provide a ProcessBoundary or
abandoned-generation recovery authority. See [MASTER_PLAN sections 151-154](docs/MASTER_PLAN.md).

An offline typed helper can prepare the next `PROVEN_EMPTY` journal event after validating the full
V2 process-use record, payload digests, canonical intent and optional OBSERVED bytes, and transition
history. It returns an event input only; it does not collect operating-system evidence, append to
the journal, acquire locks, compose a recovery proof, or grant authority. Event timestamps must not
precede the intent, retained predecessor, or final proof facts. The V2 OBSERVED payload carries no
observation timestamp, so its journal time cannot be compared to the source read. See
[MASTER_PLAN section 146](docs/MASTER_PLAN.md#146-m2-proven_empty-event-input-preparation-implemented-offline-2026-11-07).

The capsule-bound `codex.slice` cgroup-directory inventory protocol and its read-only offline
scanner are implemented. The typed snapshot requires the opt-in V2 capsule capability, validates
the locator-bearing intent, and brackets the complete direct-child listing with mount and physical
identity checks. It is inventory observation only: it does not prove process absence or authorize
recovery. `Manager.ListUnits` remains discovery-only; final exact-unit and recursive `cgroup.events`
observations remain required. systemd documents `--slice` for scope placement; the future launcher
still needs integration verification that scopes land under `codex.slice`. Evidence collection and
Runtime wiring remain open. See [MASTER_PLAN
sections 147-149](docs/MASTER_PLAN.md#149-m2-capsule-bound-cgroup-scope-directory-inventory-implemented-offline-2026-11-07).

An offline Codex recovery-lock primitive now opens and exclusively locks only the exact pre-existing
profile lock pinned by a validated v1/v2 recovery capsule. It detects contention and path/identity
replacement, and exposes held-guard revalidation. It is standalone: exact-unit stop ordering,
manager/cgroup observation, `PROVEN_EMPTY` composition, dispatch wiring and recovery authority remain
unimplemented. See [MASTER_PLAN section 142](docs/MASTER_PLAN.md#142-m2-codex-profile-recovery-lock-implemented-offline-2026-11-07).

A read-only descriptor-based cgroup v2 observer is independently reviewed and accepted.
It validates the capsule-pinned root and cgroup2 mount, manager-root identity, and only the exact
expected Codex subtree; absent paths and `cgroup.events` populated values are returned as typed local
observations. An additive snapshot API retains the mount ID, capsule-pinned mount-point identity,
and UTC start/completion times from the same validated observation pass. Nested mounts below the
pinned root remain unresolved. These observations do not prove systemd manager mapping, process
absence, lock ownership, or recovery authority; timestamps only bracket the local read.
`PROVEN_EMPTY` composition and process-boundary wiring remain open. No live operation is added. See
[MASTER_PLAN sections 138 and 145](docs/MASTER_PLAN.md#145-m2-cgroup-v2-observation-metadata-snapshot-implemented-offline-2026-11-07).

A context-managed Codex manager anchor is implemented offline and independently accepted. It
executes a sealed snapshot of the capsule-pinned `systemctl`, validates the user manager and exact
`user@UID.service` process, and holds PID, namespace, Runtime-directory and manager-root descriptors
while its caller performs further checks. It revalidates on normal exit. It does not query the exact
Codex scope, acquire the profile lock, compose a PROVEN_EMPTY proof, or grant recovery authority. See [MASTER_PLAN section
139](docs/MASTER_PLAN.md#139-m2-pinned-systemd-manager-context-implemented-offline-2026-11-07).

Codex recovery capsule v2 now captures and verifies the exact `busctl` executable identity and the
`busctl-exact-user-unit-v1` observer protocol identity. V1 bytes remain unchanged, and v1 has no
exact-unit query capability. The locator-bearing process-use intent retains the v2 executable set
while it is validated. The exact-unit observer consumes that capability offline. A standalone
exact-profile lock primitive is implemented; profile-lock recovery integration,
journal integration, PROVEN_EMPTY composition, process wiring and recovery authority remain
unimplemented. See [MASTER_PLAN section
140](docs/MASTER_PLAN.md#140-m2-recovery-capsule-v2-contract-implemented-offline-2026-11-07).

The Product owner-history contract now retains the code-owned `FIXED_FAKE_V1` execution basis and
an optional provider recovery-capsule digest on ClaimStart. Configured capsules are captured,
physically verified and immutably retained before ClaimStart; recovery loads the exact retained bytes
without comparing them with current settings. The fixed fake-only basis permits no-provider recovery
when no capsule digest exists only for interrupted invocations whose durable request identity and
Attempt lineage match the fixed fake adapter; legacy unmarked and foreign/unknown invocations stay
fenced. This grants no Codex or systemd authority and does not resolve unknown external-action outcomes. EMPTY_OWNER_ONLY and
FIXTURE_DISPATCH keep their existing payload bytes and reject Product provenance fields.

M2-02 remains open for verified account billing, paid-credit opt-in/enforcement, and full action mediation. The offline Codex subscription-only turn guard is independently accepted: a same-client preflight and unsafe in-turn notifications fail closed, while the guard stop remains latched through interrupt and cleanup. UNKNOWN and METERED profiles, and profiles reporting credits, remain ineligible; this guard does not implement paid-credit opt-in. No live billing enforcement or paid-credit behavior is verified. The approved [M2-02a admission gate](docs/DEVELOPER_EXECUTION_GATE.md) continues to refuse Developer execution without the exact mediated binding. The [TaskStore v2 migration and pagination slice](docs/TASK_STORE_PAGINATION_PROTOCOL.md) is independently accepted; it provides explicit byte-preserving v1 migration and bounded Project pages. The [quota-wait reconciliation contract](docs/QUOTA_WAIT_RECONCILIATION_PROTOCOL.md) is independently accepted, and ProductRunner now has bounded one-page discovery, Project-qualified wait records and locked due-visit revalidation. Existing process-bound owners use the typed Task/Attempt recovery binding; fixed-child Codex launch wiring and end-to-end restart acceptance remain open. Integrated resume/switch evidence, the Reviewer/Tester workflow, account profile UI, release workflows and M2 user review remain open. Reviewer/Tester definition v1 is user-approved and implemented as a passive source, but remains inactive and unregistered. M3 is sequenced after M2 exit. See [M2-02 guard acceptance](docs/MASTER_PLAN.md#127-m2-offline-codex-subscription-turn-guard-implemented-and-accepted-2026-11-07), and [MASTER_PLAN sections 161 and 237](docs/MASTER_PLAN.md#237-m2-reviewertester-definition-v1-implemented-offline-2026-11-09).

Two accounts are provisioned in Harness-owned homes. Bounded Codex Home verification used all 10 previously authorized short threads; that allowance is exhausted. The [live verification report](docs/research/CODEX_LIVE_VERIFICATION.md) records observed behavior and remaining gaps. That offline control acceptance grants no live turns; the separate 2026-11-30 owner decision authorizes live checks needed for M2 within ordinary quota and current Product limits. Paid use remains prohibited; see the [current live-test boundary](docs/M2_LIVE_ADMISSION.md#current-boundary).

**M1 is accepted** (2026-11-03): the offline fake-provider end-to-end milestone passed an independent milestone audit and the user's live UI review; see [M1 acceptance](docs/M1_ACCEPTANCE.md). It is fixture-only; product Runtime, product Roles and live providers remain outside it. The accepted M1 integration: the independently reviewed core (restart parking of unresolved originals, durable cancellation and fixed fake scenarios; see [fixture history restart](docs/FIXTURE_HISTORY_RESTART.md), [fixture cancellation](docs/FIXTURE_CANCELLATION.md) and [fixture scenarios](docs/FIXTURE_SCENARIOS.md)) merged with the protected loopback [fixture application API](docs/FIXTURE_APPLICATION_API.md) and the Project/Task/Runtime [UI integration](docs/UI_INTEGRATION.md). It is fixture-only and offline: a fake provider, no product Runtime, no product Role and no live provider. The API and UI deltas passed independent review. The frozen full suite on `132b421` passed 2084 tests, and an installed-package UI acceptance in a real browser passed all 11 M1 criteria on the `132b421` wheel. An original parked at a restart reads as UNRESOLVED in the API and a cancellation request for it reports UNRESOLVED without changing any execution fact; that is covered by real child-owner crash and restart tests. Product Runtime acceptance remains open. The older paragraphs below describe the earlier accepted slices; where they say retained history blocks another START, or that e4c4, transport, cancellation or the integrated UI are open, the accepted M1 integration supersedes them.

Before that, the [installed fixture owner dispatch](docs/FIXTURE_OWNER_DISPATCH.md) was independently accepted, source `d784118`. One owner discovers retained submissions, runs one fake Task at a time, and drains all work before STOP, recovery or lease release. Independent focused checks passed 187 tests; the frozen full suite passed 1656 tests in 736.39 seconds. Locked tools, both mypy modes, wheel/sdist and a source-external installed-child smoke with 47 exact runtime pins passed. The smoke verified Project revisions 1 and 2, audited CLOSED results, STOPPED and refused retained-history restart. The accepted [protocol](docs/FIXTURE_OWNER_DISPATCH_PROTOCOL.md), [existing Task resources](docs/FIXTURE_TASK_RESOURCES.md), [owned visit](docs/FIXTURE_OWNED_VISIT.md) and [integration sequence](docs/FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md) remain the boundaries. Execution is fixture-only and single-generation: retained intent/observation history blocks another START; crashed nonterminal owners are not taken over. The accepted core integration above supersedes these single-generation restart limits. M1 and product Runtime acceptance remain open.

Development resumed from the unfinished e4c2 worktree after supported read-only Codex CLI `account/rateLimits/read` at `2026-10-27T20:51:39Z` for `/home/sr/codex-work` reported 98 percent five-hour and 27 percent weekly remaining, actual 300/10080-minute windows, without a model turn.

Development resumed from the unfinished e3b preparation checkpoint after a supported read-only Codex CLI `account/rateLimits/read` observation at `2026-10-25T14:57:49Z` reported 98 percent five-hour and 84 percent weekly remaining for the current `/home/sr/codex-home` profile, without a model turn. M1-05c2 and M1-05d1 are independently accepted. M1-05d2 [local operator commands](docs/LOCAL_OPERATOR.md) are independently accepted. The [M1-05e sequence](docs/FIXTURE_SUBMISSION_SEQUENCE.md) and [e1 pure request model](docs/SUBMISSION_CONTRACTS.md) are independently accepted. The standalone [e2 catalog backend](docs/FIXTURE_SUBMISSION_CATALOG.md) and global index-integrity refinement to its [protocol](docs/FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md) are independently accepted. It retains opaque requests and original receipts with bounded discovery. The [e3a validated registration facade protocol](docs/FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md) and its [validated registration facade](docs/FIXTURE_SUBMISSION_SERVICE.md) are independently accepted; the [e3b preparation protocol](docs/FIXTURE_TASK_PREPARATION_PROTOCOL.md) is independently accepted; its [configuration-only preparation context](docs/FIXTURE_TASK_PREPARATION.md) is independently accepted. Preparation copies bounded exact history into a durably bound Task directory and retains a per-Task lease; it creates no Task or dispatch authority. The [e4a immutable Runtime mode protocol](docs/FIXTURE_RUNTIME_MODE_PROTOCOL.md) is independently accepted; its [standalone journal extension](docs/FIXTURE_RUNTIME_MODE.md) is independently accepted, with no dispatcher. The [e4b journal split and pure intent contract](docs/FIXTURE_DISPATCH_SEQUENCE.md) passed independent decision review; its [pure intent model](docs/DISPATCH_INTENT_CONTRACTS.md) is independently accepted, without persistence or execution. The [immutable intent retention protocol](docs/DISPATCH_INTENT_STORAGE_PROTOCOL.md) is independently accepted; its [standalone backend](docs/DISPATCH_INTENT_STORAGE.md) is independently accepted. It retains original internal claims and receipts, without observation or dispatch authority. The facade checks complete fixture inputs and selected source configuration before a new registration. It creates no Task and grants no dispatch authority.

M0-01 through M0-03 are complete: the package has a locked Python toolchain, versioned configuration/execution/provider exchange data contracts, and focused tests. The contract slices passed independent review; M0-02 execution contracts also passed 50 targeted adversarial probes. M0-05 has an independently accepted test-only recovery experiment, M0-06 has an accepted local lifecycle design, and M1-01a/M1-02 provide standalone SQLite configuration persistence, and M1-01b provides execution-store interfaces and scoped artifact resolution, and M1-03 provides an explicitly opted-in offline fake adapter. M1-04a provides an independently accepted standalone SQLite per-Run execution journal/history backend. M1-04b provides independently accepted complete provider invocation request/response persistence. M1-04c provides an independently accepted explicitly opted-in offline Run graph bridge. M1-04d provides independently accepted standalone artifact-byte persistence and history-backed size/SHA-256 verification. M1-04e provides an independently accepted explicitly opted-in deterministic artifact evaluator for fixture Tasks. M1-04f provides an independently accepted bounded current-Task lifecycle journal, without post-Run terminalization. M1-04g provides independently accepted exact historical Run receipts and scoped Attempt invocation lookup. M1-04h provides independently accepted recoverable publication of artifact bytes into a Task's selected Run and Task references, including a recomputed fixture evaluation report as validation evidence, without Task completion. M1-04i provides independently accepted terminal Run projection from a settled retained invocation receipt, without a Task terminal state. M1-04j lets the Task journal record COMPLETED, FAILED or CANCELLED after Run attachment only with closure evidence it verifies itself on write and every read. M1-04k provides an independently accepted fixture-gated closure coordinator that derives that evidence from settled facts, recomputes the selected report and writes the terminal Task idempotently. M1-04l provides an independently accepted fixture-gated, re-entrant LangGraph task graph that drives one complete fake Task path through all of these steps, with a whole-path crash matrix. The local Control Plane bootstrap serves health and technical API docs, but M1-05 remains partial. At M1-04 acceptance there was no Runtime for product Tasks, product Role activation, or validated live-provider integration, and the local UI shell did not provide integrated Task workflows. Later Product path and UI status is recorded in MASTER_PLAN sections 371-385 and summarized above.

The [M1-04 offline milestone passed independent acceptance](docs/M1_04_ACCEPTANCE.md). The M1-05a pure lifecycle contracts, M1-05b standalone EMPTY_OWNER_ONLY [control journal](docs/RUNTIME_CONTROL_STORAGE.md), and M1-05c1 [local owner primitives](docs/LOCAL_OWNER_PRIMITIVES.md) are independently accepted. The [M1-05c2 empty-owner protocol](docs/EMPTY_OWNER_PROCESS_PROTOCOL.md) passed independent decision review. Its [standalone empty-owner process](docs/EMPTY_OWNER_PROCESS.md) passed independent acceptance for local EMPTY_OWNER_ONLY ownership and process control. The [M1-05d1 local service](docs/LOCAL_CONTROL_SERVICE.md) is also independently accepted with separate lazy configuration and Runtime stores; see the [development handoff](docs/MASTER_PLAN.md#11-development-handoff).

Development resumed on 2026-10-25 after a supported read-only Codex CLI `account/rateLimits/read` observation at `2026-10-25T08:07:02Z` reported 97 percent five-hour and 100 percent weekly remaining. No thread or model turn was started for that observation.

Scoped provider feasibility (M0-04) remains open. At that M0-07 status point the visual direction and navigation basis was user-approved and Product UI implementation remained open; later Product UI implementation is recorded in MASTER_PLAN sections 378-385. The M0-06 local lifecycle and [M1-05 implementation design](docs/RUNTIME_CONTROL_DESIGN.md) are accepted; M1-05a pure START/STOP and owner contracts are independently accepted. The standalone empty-owner process and combined c1/c2 ownership gate are independently accepted; M1-05d1 service wiring is accepted; M1-05d2 local operator commands are accepted; M1-05e/f integrated submission/restart/status and Task cancellation remain open; single-generation fixture dispatch is independently accepted. SQLite configuration persistence passed acceptance; Execution-store interfaces and the M1-03 offline fake boundary passed acceptance; the per-Run execution backend is implemented; the provider invocation journal is independently accepted; the bounded offline graph bridge is independently accepted; artifact and evaluation-report publication, terminal Run projection, journal-verified closure evidence, the closure coordinator and the fixture Task graph are independently accepted. The M1-04 offline milestone passed independent acceptance. Production persistence and recovery still require the M1 integration work. These schema checks do not claim provider isolation, authentication, quota handling, or spending controls work.

The user accepted the [interactive UI prototype](docs/ui-review/README.md) as the M1 visual and navigation basis on 2026-10-29. It includes both themes and fixture states. The independently accepted [local UI shell](docs/UI_SHELL.md) implemented that direction with real health status and honest unavailable states; Project, Task and Runtime data were not then connected. Later Product data views are recorded in MASTER_PLAN sections 378-385; full M1-06 acceptance remains open.

The [Product UI screen passes](docs/ui-spec/README.md) preserve the observed requirements and
current API support for the Product dashboard. The original `artifacts/dashboard` prototype is no
longer present. The Product shell and Status Board have implemented these screens, with the existing
fixture UI still available; further UI redesign was deferred by the owner on 2026-11-27.

## Start here

Humans and development agents should read this README first. Agents must then read [AGENTS.md](AGENTS.md) before making changes.

| Document | Purpose |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Binding contributor instructions, ownership, Git workflow, verification and safety rules |
| [Product specification](Agent-Harness.md) | Consolidated target architecture, concepts, behavior, open gates and acceptance requirements |
| [Engineering team and SDLC catalog](docs/ENGINEERING_TEAM_AND_SDLC.md) | Design guidance for choosing a Luna, Terra or Sol supervisor and assigning GPT or Claude workers by task and budget |
| [Master plan](docs/MASTER_PLAN.md) | Delivery sequence, dependencies, first-release candidate and evidence required per work item |
| [Remaining M2 delivery plan](docs/M2_DELIVERY_PLAN.md) | Current accepted foundation, remaining work cards, dependencies, ownership boundaries and M2 acceptance coverage |
| [M3-M7 delivery plan](docs/POST_M2_DELIVERY_PLAN.md) | Planned later slices, entry/exit gates, required failure evidence and conditional storage migration |
| [Architecture decisions](docs/ARCHITECTURE_DECISIONS.md) | Accepted constraints and proposed mechanisms that still need validation |
| [UI design brief](docs/UI_DESIGN_BRIEF.md) | Neumorphic visual direction, light/dark themes, navigation and design-review requirements |
| [Quota reference research](docs/research/QUOTA_REFERENCE.md) | Read-only observations from the earlier prototype and the limits of that evidence |
| [Recovery prototype](docs/research/RECOVERY_PROTOTYPE.md) | Test-only journal/checkpointer ordering, fake-effect crash matrix, and evidence limits |
| [Local Runtime lifecycle](docs/LOCAL_RUNTIME_LIFECYCLE.md) | M0-06 design for ownership, commands, bounded shutdown and workspace policy; not implemented |
| [Runtime control implementation design](docs/RUNTIME_CONTROL_DESIGN.md) | Accepted M1-05a-f sequence and boundaries for journal, ownership, dispatch and cancellation |
| [Local owner primitives](docs/LOCAL_OWNER_PRIMITIVES.md) | Independently accepted fixed-name Linux lock lease and bounded process observations; no Runtime process or journal mutation |
| [Local owner process sequence](docs/RUNTIME_OWNER_PROCESS_DESIGN.md) | Accepted c1 primitives and c2 local empty-owner process gate |
| [Runtime control storage](docs/RUNTIME_CONTROL_STORAGE.md) | Standalone EMPTY_OWNER_ONLY SQLite command/owner journal, independently accepted; no process or lock authority |
| [Runtime lifecycle contracts](docs/RUNTIME_CONTRACTS.md) | Pure owner/process identity, owner record and START/STOP command/acknowledgment data; no Runtime process or journal |
| [Runtime control journal protocol](docs/RUNTIME_CONTROL_JOURNAL_DESIGN.md) | Independently accepted M1-05b owned format and atomic mutation API |
| [Empty owner process protocol](docs/EMPTY_OWNER_PROCESS_PROTOCOL.md) | Accepted M1-05c2 launch/control/recovery protocol |
| [Standalone empty owner process](docs/EMPTY_OWNER_PROCESS.md) | Independently accepted local control-only START/STOP API and bounded process entry |
| [Local control service design](docs/LOCAL_CONTROL_SERVICE_DESIGN.md) | Accepted independent configuration/control Python facade contract |
| [Validated intent-binding context](docs/FIXTURE_INTENT_BINDING.md) | Independently accepted actual preparation/control binding with retained child lease; no dispatch |
| [Fixture Runtime resource protocol](docs/FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md) | Accepted e4c1 fixed existing-resource protocol; no provisioning or ownership |
| [Fixture owner process protocol](docs/FIXTURE_OWNER_PROCESS_PROTOCOL.md) | Accepted e4c2 ownership/control-only process and conservative recovery gates; separate implementation independently accepted |
| [Fixture owner process](docs/FIXTURE_OWNER_PROCESS.md) | Control-only fixture START/STOP/inspection implementation and limits |
| [Installed fixture owner dispatch](docs/FIXTURE_OWNER_DISPATCH.md) | Independently accepted single-generation fake dispatch, bounded discovery, complete STOP/failure drain and explicit restart limits |
| [Fixture dispatch integration sequence](docs/FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md) | Accepted e4c3 sequence and implementation; e4c4 restart and e4d acceptance remain open |
| [Existing fixture Task resource protocol](docs/FIXTURE_TASK_RESOURCES_PROTOCOL.md) | Accepted e4c3a existing-file composition contract and implementation; no independent execution authority |
| [Fixture Runtime resource factory](docs/FIXTURE_RUNTIME_RESOURCES.md) | Independently accepted fixed existing-resource binding; no owner or dispatch authority |
| [Fixture journal integration acceptance](docs/M1_05_E4B3_ACCEPTANCE.md) | Independently accepted combined e4b3 data integration; no owner or dispatch authority |
| [Observation fact audit](docs/FIXTURE_OBSERVATION_AUDIT.md) | Independently accepted exact-revision and journal-closure support classification; no execution authority |
| [Observation fact-audit protocol](docs/FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md) | Accepted exact-revision/closure support protocol with honest caller-only transient statuses; implementation independently accepted |
| [Validated intent binding protocol](docs/FIXTURE_INTENT_BINDING_PROTOCOL.md) | Accepted context protocol binding actual preparation/control facts before retention; implementation independently accepted |
| [Historical control-fact protocol](docs/RUNTIME_CONTROL_HISTORY_PROTOCOL.md) | Accepted read-only global-cutoff protocol for selected owner/command; no historical head or dispatch authority |
| [Observation journal](docs/DISPATCH_OBSERVATIONS.md) | Independently accepted caller-reported runner returns, unchanged original context and separate observer; no Task or retry authority |
| [Observation protocol](docs/DISPATCH_OBSERVATION_PROTOCOL.md) | Accepted caller-report protocol for the standalone backend; no execution authority |
| [Intent retention backend](docs/DISPATCH_INTENT_STORAGE.md) | Independently accepted immutable intent/original-receipt persistence; no observations or execution |
| [Intent retention protocol](docs/DISPATCH_INTENT_STORAGE_PROTOCOL.md) | Accepted e4b2a bounded immutable claim retention; no observations or execution |
| [Pure fixture dispatch intent](docs/DISPATCH_INTENT_CONTRACTS.md) | Implemented e4b1 immutable caller/catalog/owner/configuration claims independently accepted; no journal or dispatch |
| [Fixture dispatch sequence and intent contract](docs/FIXTURE_DISPATCH_SEQUENCE.md) | Accepted e4b1 pure intent specification; retention/integration are accepted, e4c3 dispatch is accepted; e4c4 restart and e4d acceptance remain gated |
| [Fixture Runtime mode boundary](docs/FIXTURE_RUNTIME_MODE.md) | Explicit immutable fixture journal mode independently accepted, same owned format and guarded operation snapshots; separate owner process |
| [Fixture Runtime mode protocol](docs/FIXTURE_RUNTIME_MODE_PROTOCOL.md) | Accepted e4a explicit immutable journal mode and operation-snapshot identity; no dispatch implementation |
| [Fixture Task preparation](docs/FIXTURE_TASK_PREPARATION.md) | Independently accepted e3b configuration-only context; bounded exact history, recoverable binding and retained child lease |
| [Fixture Task preparation protocol](docs/FIXTURE_TASK_PREPARATION_PROTOCOL.md) | Accepted e3b source/target, filesystem recovery and lease contract; no dispatch authority |
| [Fixture submission facade](docs/FIXTURE_SUBMISSION_SERVICE.md) | Independently accepted e3a full-spec/configuration validation and exact retained registration; no Task preparation or dispatch |
| [Fixture submission facade protocol](docs/FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md) | Accepted e3a validation, replay and fixed-path boundaries; e3b preparation separately gated |
| [Fixture submission catalog](docs/FIXTURE_SUBMISSION_CATALOG.md) | Independently accepted e2 opaque retention, original receipts and bounded discovery; no Task or dispatch |
| [Fixture submission catalog protocol](docs/FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md) | Accepted e2 storage/recovery design with global small-index integrity checks |
| [Fixture submission request contract](docs/SUBMISSION_CONTRACTS.md) | Accepted e1 pure bounded opaque request, canonical payload/request digests; no state or execution |
| [Fixture submission sequence](docs/FIXTURE_SUBMISSION_SEQUENCE.md) | Accepted M1-05e gates and first pure bounded request envelope; e2 catalog accepted, no dispatch |
| [Local operator protocol](docs/LOCAL_OPERATOR_PROTOCOL.md) | Accepted M1-05d2 bounded local commands, public projections and exact retry semantics |
| [Local operator commands](docs/LOCAL_OPERATOR.md) | Independently accepted configuration and empty-owner CLI operations, bounded JSON and public status projections |
| [Local control service](docs/LOCAL_CONTROL_SERVICE.md) | Independently accepted synchronous configuration/control facade; no operator commands or HTTP writes |
| [Configuration, execution and provider contracts](docs/CONTRACTS.md) | Versioned schemas, field rules, relationships, and limitations |
| [Configuration storage](docs/STORAGE.md) | Synchronous immutable SQLite Project revisions/snapshots, CAS writes, schema and API limits |
| [Execution storage boundary](docs/EXECUTION_STORAGE.md) | Per-Run interfaces, SQLite journal/history and exact artifact lookup; graph integration remains open |
| [Task lifecycle journal](docs/TASK_STORAGE.md) | Current Task revisions, immutable policy/Run binding, bounded transitions and full-chain validation |
| [TaskStore pagination protocol](docs/TASK_STORE_PAGINATION_PROTOCOL.md) | Accepted v1-to-v2 migration and bounded Project-scoped Task pages; no Runtime owner or scheduler |
| [Quota-wait reconciliation protocol](docs/QUOTA_WAIT_RECONCILIATION_PROTOCOL.md) | Accepted bounded discovery and locked due revalidation over authoritative Project Task pages; typed Task/Attempt recovery binding is implemented offline; one live post-reboot recovery is recorded in MASTER_PLAN section 372, but full recovery acceptance remains open |
| [Product Runtime owner protocol](docs/PRODUCT_RUNTIME_OWNER_PROTOCOL.md) | Accepted offline owner design; child START and fake-only scheduler/STOP drain are implemented; typed Task/Attempt recovery binding is implemented offline; one live post-reboot recovery is recorded in MASTER_PLAN section 372, but full recovery acceptance remains open |
| [Product Runtime control protocol](docs/PRODUCT_RUNTIME_CONTROL_PROTOCOL.md) | Accepted immutable PRODUCT_DISPATCH mode; command registration, fake-only child START/READY, STOP/ConfirmStop coordination, fixed-resource digest, execution-basis and optional capsule-digest history are implemented |
| [Product Runtime resource and binding protocol](docs/PRODUCT_RUNTIME_RESOURCES_PROTOCOL.md) | Accepted fake-only manifest/resource boundary and generation-persisted digest; Task workspace identity, recovery scan and typed Task/Attempt binding for existing process-bound owners are implemented; one live post-reboot recovery is recorded in MASTER_PLAN section 372, but complete recovery acceptance remains open |
| [Product Task resume storage protocol](docs/PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md) | Standalone SQLite request/claim store, v3 fixed-resource binding, queue-only route, recovery-first ProductRunner delivery and owner-loop integration accepted offline; P3 host acceptance remains open; live Codex use is recorded in MASTER_PLAN sections 371-377 |
| [Task closure evidence](docs/TASK_CLOSURE.md) | Post-Run terminal Task states bound to an exact terminal Run revision, the retained receipt and a decoded verified report; journal-side validation on every read |
| [Task closure coordinator](docs/TASK_CLOSURE_COORDINATOR.md) | Fixture-gated derivation of closure evidence, report selection and recomputation, idempotent terminal Task write |
| [Fixture Task graph](docs/FIXTURE_TASK_RUNNER.md) | Re-entrant LangGraph task graph over the accepted steps, runner lock, read-only preflight and whole-path crash matrix; fixture only |
| [Artifact content storage](docs/ARTIFACT_CONTENT.md) | Immutable scoped bytes, bounded SQLite reads and history-backed byte identity verification |
| [Fixture Task evaluation](docs/TASK_EVALUATION.md) | Pinned deterministic artifact comparisons and immutable reports; no Task transition or product acceptance |
| [Artifact publication](docs/ARTIFACT_PUBLICATION.md) | Ordered content/Run/Task publication, settled-Run fence, idempotent re-invocation and recomputed fixture report bytes; no Task completion |
| [Terminal Run projection](docs/RUN_TERMINAL_PROJECTION.md) | Settled one-Attempt receipt to terminal Attempt/Action/Step/Run records, reconciliation and inconsistency boundaries; no Task terminal state |
| [Scoped durable history](docs/HISTORY_LOOKUPS.md) | Exact historical Run receipts and retained invocation lookup per scoped Attempt |
| [Provider invocation journal](docs/PROVIDER_INVOCATIONS.md) | Typed request/response retention, dispatch ordering and the product live-action journal; fixture and product formats stay separate |
| [Offline Run graph](docs/OFFLINE_RUN_GRAPH.md) | Fixture-only journal/checkpoint reconciliation, local ownership and checkpoint-reference projection; no Task acceptance |
| [Offline fake provider](docs/FAKE_PROVIDER.md) | Explicit test-only adapter, typed outcomes, bounded cooperative cancellation and simulated policy boundary |
| [Codex profile home](docs/CODEX_PROFILE_HOME.md) | M2-01a: Harness-owned per-profile CODEX_HOME layout, generated hardened config, child environment allowlist, app-server argv and JSON-RPC method policy; explicit inputs with no ambient import |
| [Codex app-server client](docs/CODEX_APP_SERVER_CLIENT.md) | M2-01b: asyncio JSON-RPC stdio client for `codex app-server`: policy-checked calls, bounded buffers, decline-only server request fallbacks, process teardown; fake-server tests and earlier bounded live evidence |
| [Codex quota observation](docs/CODEX_QUOTA.md) | M2-01d: read-only per-profile quota and billing observation via `account/rateLimits/read`; fail-closed classification; first authenticated reads recorded in MASTER_PLAN section 96 |
| [M2 integration design](docs/M2_INTEGRATION_DESIGN.md) | Accepted runner/profile-switch and process-recovery design; the M2 delivery plan maps current remaining work and MASTER_PLAN retains dated evidence |
| [M2 runner design](docs/M2_RUNNER_DESIGN.md) | Accepted M2-03d design; catalog, product projection/closure and the fake-backed runner core are implemented; Codex composition is accepted; live owner and UI use is recorded in MASTER_PLAN sections 371-385; full M2 acceptance remains open |
| [Product provider-runtime configuration](docs/PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md) | Strict Codex settings, launch binding, V2 capture, immutable retention, and ClaimStart digest binding are implemented offline; process-boundary recovery and live provider gates remain open |
| [Developer Role definition](docs/roles/developer.md) | User-approved v1 with accepted offline command/file enforcement; catalog activation and live Developer use are recorded in MASTER_PLAN sections 371-377, while complete live-isolation gates remain open |
| [Reviewer/Tester Role definition](docs/roles/reviewer-tester.md) | User-approved v1 passive source with no capability or permission grants; catalog activation and live Reviewer use are recorded in MASTER_PLAN sections 376-377 |
| [M2 Reviewer/Tester workflow contract](docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md) | Independently reviewed and user-approved W2 contract; workflow implementation and activation are recorded in MASTER_PLAN sections 376-377; full M2 acceptance remains open |
| [Product catalog](docs/PRODUCT_CATALOG.md) | Approved Role revisions, Agents, profiles, live restrictions and immutable snapshot provenance |
| [Product closure](docs/PRODUCT_CLOSURE.md) | PRODUCT multi-Step/Attempt projection, reconciliation and stored user-review closure; FIXTURE rules preserved |
| [Product runner](docs/PRODUCT_RUNNER.md) | Library submit/run/review and recovery-only calls, quota gate, generation dispatch fence, bounded retries and profile switching; live owner integration is recorded in MASTER_PLAN sections 371-377; integrated profile switching and full M2 acceptance remain open |
| [Codex runner composition](docs/CODEX_RUNNER.md) | Provider-local adapter/quota/recovery ports and exact-version evidence; fake-server whole-path test under real local scopes |
| [Task workspaces](docs/TASK_WORKSPACES.md) | Per-Task worktrees and runner-owned checkpoint commits with explicit git metadata and configuration |
| [Codex scope launch](docs/CODEX_SCOPE_LAUNCH.md) | Profile locks inherited by child processes, systemd scopes and cgroup-empty teardown evidence |
| [Codex adapter](docs/CODEX_ADAPTER.md) | M2-01c: `ProviderAdapter` for Codex app-server: version, layer, account and settings checks, approvals routed to the Harness authorizer, interrupt/cancel, honest outcomes; offline tests and earlier bounded live evidence, current scoped/hardened live acceptance open |
| [Codex CLI inventory](docs/research/CODEX_CLI_INVENTORY.md) | Read-only codex-cli capability inventory (earlier release) (invocation, config isolation, sandbox, sessions, quota, auth, billing) |

This README is the entry point and current overview. The linked documents carry detailed requirements and decision status; proposed mechanisms must not be described as implemented or accepted without evidence.

## Product foundations

- **Independent Runtime.** Harness owns its configuration, instructions, Roles, plugins, MCP catalog, skills, profile references, and task/session state. It must not automatically inherit Codex/Claude homes, native instructions, hooks, extensions, credentials, sessions, or billing fallback settings. Developer instructions used to build this repository are separate from product Runtime instructions.
- **Projects own their context.** Each Project selects its instructions, Agents, enabled capabilities, permissions, and resource policies. Global registration does not enable a capability in every Project.
- **Roles are developed individually.** Every product Role is designed, implemented, reviewed, and accepted separately in collaboration with the user. Example Role names and development-session agents are not approved product Roles.
- **Agents and accounts are distinct.** A registered Agent binds a Role to a provider/profile. Multiple Agents can share account capacity; their existence does not create additional quota.
- **Safety is part of the baseline.** Unapproved paid API use, purchased credits, top-up, and paid fallback are forbidden. Unknown billing fails closed. Explicit spending permission must have scope and enforceable limits.
- **Recovery needs evidence.** Durable task records and graph checkpoints require a reconciliation protocol. An ambiguous external action must not be blindly replayed. Pinned configuration must not preserve revoked permission.
- **Visual quality starts with the first release.** Neumorphism, light/dark themes, readable controls, visible focus, and convenient navigation are required. Representative screens and shared tokens are reviewed before substantial frontend work.

Codex CLI and Claude Code are target execution adapters, not sources of inherited product behavior. A provider capability that cannot satisfy the isolation and safety requirements is unsupported until independently verified.

## Architecture and planned stack

The Control Plane remains available while Runtime is stopped. It manages configuration, preflight, task operations, and observable results. Runtime coordinates task execution through LangGraph, provider adapters, scheduling, authorization, and durable state.

| Area | Planned choice or boundary |
| --- | --- |
| Core language | Python 3.13.12 (`>=3.13,<3.14`), selected through `.python-version`; tested with uv 0.11.3 |
| Workflow | LangGraph offline bridge, deterministic fixture evaluation, bounded Task journal, artifact/report publication, terminal Run projection, journal closure evidence and closure coordinator, composed by a fixture-gated re-entrant LangGraph task graph; Harness owns policy; no product Runtime driver yet |
| Control Plane | FastAPI and a web interface; frontend framework remains open |
| Validation and concurrency | Pydantic and `asyncio` |
| Initial persistence | Separate SQLite configuration, current Task, per-Run execution, invocation and artifact-content stores; bounded offline graph reconciliation; journal-verified post-Run Task closure evidence and a closure coordinator |
| Execution | Provider adapters with explicitly provisioned Harness-owned profiles and allowlisted inputs |
| Verification | `pytest`, fake-provider/process fixtures, relevant failure-path and UI checks |
| Later scaling | PostgreSQL or multiple workers only when justified by operational needs |

The lock currently resolves FastAPI 0.161.1, Uvicorn 0.54.0, Pydantic 2.14.1, LangGraph 1.2.16, and `langgraph-checkpoint-sqlite` 3.1.2. LangSmith 0.14.12 is a direct pinned runtime dependency for scoped tracing suppression in the offline bridge. HTTPX 0.28.1, langchain-core 1.7.0, Ruff 0.17.2, mypy 1.20.2, pytest 8.4.2, pytest-asyncio 1.4.0, and pytest-timeout 2.4.0 are in the development group. Pytest enforces a 120-second per-test timeout. `uv.lock` fixes transitive versions. These versions have compatibility evidence only for the focused checks below; provider support and product behavior remain unverified. The host Python 3.14 interpreter is not used by this project.

## First release and later work

The candidate first release is a basic one-provider Harness: one configured Project, one user-accepted product Role, a considered themed UI, task submission/results/cancellation, and proven persistence, isolation, authorization, and recovery. The user owns the exact release scope and promotion into `main`.

The full roadmap is broader: additional profiles/providers, delegation, adaptive quota allocation, project-scoped Plugin/MCP catalogs, dynamic skills, extension factories, and conditional storage/worker scaling. These features do not automatically belong in the first release. The target adaptive reserve is a best-effort 25 percent, not a claim of precisely measurable remaining quota.

Delivery proceeds through contracts/feasibility (M0), an offline fake-provider slice (M1), and the first live-provider candidate (M2), followed by individually verified later increments. See the [master plan](docs/MASTER_PLAN.md) for dependencies and acceptance evidence.

Developer-work quota pausing is governed by [AGENTS.md](AGENTS.md) and applies to repository development sessions only: at a fresh five-hour reading of 10 percent or less, finish the current task, leave a handoff, then pause new work. Unknown quota stays unknown and must not trigger a hidden model probe. This is not a product Runtime feature.

## Development and release workflow

- Main preparation is complete. Work on a dedicated topic branch in a separate Git worktree based on `develop`.
- `develop` is the development and integration branch. Deliver small cohesive changes, verify them, review the relevant risks, then integrate into `develop`.
- Only the user or an agent acting on an explicit user request promotes selected components into `main`. Never automatically merge the full development branch into a release.
- Remote writes require authorization. Permission for the initial `main` push is not standing permission to push or release future changes.

Example for a new implementation task, run from an up-to-date local checkout:

```sh
git worktree add -b feat/task-contracts ../agent-harness-worktrees/task-contracts develop
git -C ../agent-harness-worktrees/task-contracts status --short --branch
```

The example creates a development worktree; it does not start implementation or authorize any merge or push. Read [AGENTS.md](AGENTS.md) for ownership, delegation, language, secrets, and verification rules.

## Setup, running, and verification

Prerequisites are uv 0.11.3 and Python 3.13.12, selected from `.python-version`. The launcher uses locked dependencies and the repository's `.venv`; its first run may download the selected interpreter or locked packages. It does not read `.env` or native CLI configuration, load credentials, invoke a model/provider, or start the product Runtime.

From the repository root, start the local bootstrap with:

```sh
./launcher.sh
./launcher.sh --port 8123
./launcher.sh --fixture-root /absolute/path/to/fixture-root
./launcher.sh --product-state-root /absolute/path/to/existing-root \
  --product-runtime-id runtime.main \
  --product-snapshot-binding project.main:3:snapshot.main
```

`--fixture-root` (an absolute path) enables the offline, test-only fixture API under `/api/v1` and the integrated UI. An absent directory is created with mode 0700; an existing one is only validated and never repaired. With an explicit fixture root the SUCCESS, HOLD, UNSAFE_ACTION and PROVIDER_AUTH_ERROR fake scenarios are enabled. Without a fixture or Product configuration only `/api/v1/status` answers and every other API route returns 503. A root provisioned before the cancellation database (`cancellations.sqlite`) existed is refused at startup (fail closed, never repaired or completed in place) and must be recreated. Starting the fixture launcher does not start a Runtime: START is an explicit UI/API action that launches a fixture owner with the fake provider. The candidate is not accepted.

`--product-state-root`, `--product-runtime-id` and one or more `--product-snapshot-binding PROJECT_ID:REVISION:SNAPSHOT_ID` options enable the Product API and UI. It lists current TaskStore records, queues Task requests and exposes Runtime START/STOP controls over existing resources. The absolute Product root, its fixed stores, Runtime manifest and ownership files must already exist and pass validation. The server refuses invocation-store format migration and snapshot bindings that do not match the configured Runtime Projects. Product mode does not provision or repair the root or fixed stores. Runtime START selects Fixed fake by default; the UI requires a separate explicit, confirmed Codex live selection before the server can dispatch with the pinned live composition. Ordinary status reads do not start a provider. Fixture and Product roots are mutually exclusive.

The script also works when invoked by its path from another current directory.
The default URL is `http://127.0.0.1:8000/`, which redirects to the local UI shell at `/ui/`; technical API docs remain at `/docs`. `/health` reports process liveness and whether Product command routes are configured; it does not report Runtime liveness or readiness. The launcher binds only to `127.0.0.1` and does not open a browser. Product mode populates the UI with bound Product Project, Task and recorded Runtime data.

The accepted local operator uses the same locked installed package, independently
of the bootstrap server:

```sh
uv run --locked python -I -m agent_harness.control_plane.operator --help
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/owned/root --runtime-id runtime.main runtime-inspect
```

Codex profile recovery (owner only; `verify` is a live provider call, no model turn):
`... operator codex-profile observe <profile> --profiles-root <root>` and
`... operator codex-profile verify <profile> --profiles-root <root>` after the terminal login
described in the [credential protocol](docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md).

The explicit state root must already be canonical, owned by the current UID and
safe from group/other writes. Inspection can initialize its Runtime journal and
lock; it does not start an owner. The other seven [operator operations](docs/LOCAL_OPERATOR.md)
import one bounded JSON request from a regular file or stdin. START/STOP require
complete immutable commands; they control only the empty owner. Responses omit
owner tokens and distinguish durable outcomes from non-atomic observations.
No Task execution, HTTP writes, product UI or live provider is enabled.

The package can be installed and checked reproducibly with the following commands (using uv 0.11.3 and Python 3.13.12):

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked mypy --no-incremental src tests
uv run --locked pytest -q
uv build --wheel --sdist --out-dir dist
```

The independently accepted [F05 whole-run cancellation drain](docs/FIXTURE_TASK_RUNNER.md#cancellation-drain) passed 10 new cancellation cases, 134 frozen focused runner/bridge/cancellation tests and 1292 frozen full-suite tests (385.22 s), locked sync, Ruff lint/format, both mypy modes (106 files), wheel/sdist and a source-external installed-wheel blocked-write/BUSY/cancel/drain/re-entry smoke. All 47 applicable exact runtime pins, 203 exports/85 package schema exposures, 118 direct schemas and the other 49 production files were preserved. Structural checks and independent lifetime-risk acceptance passed. Noncooperative awaited work may delay cancellation; Runtime owner/action/drain integration remains open.

The independently accepted [e4b3c observation audit](docs/FIXTURE_OBSERVATION_AUDIT.md) passed 47 focused and 1282 frozen full-suite tests (364.63 s), locked sync, Ruff lint/format, both mypy modes (105 files), wheel/sdist and source-external installed-wheel bound/report/closure/BUSY/refusal checks at selected revisions 1/2. All 47 applicable exact runtime pins matched; the smoke environment also contains development helpers. Preservation checks matched 203 package exports/85 schema exposures (including Runtime exports), 117 prior direct-module schemas and all 49 existing source files. Structural checks and independent risk acceptance passed. The combined e4b3 data-integration gate subsequently passed independent acceptance on unchanged source; e4c2 ownership is subsequently independently accepted; e4c3 dispatch/drain is subsequently accepted; e4c4 restart and e4d acceptance remain open.

The independently accepted [e4b1 pure intent model](docs/DISPATCH_INTENT_CONTRACTS.md) passed 6 focused and 1109 final-source full-suite tests (332.16 s), locked sync, Ruff lint/format, both mypy modes (91 files), wheel/sdist, source-external exact-lock genuine preparation/intent interoperability at selected revisions 1/2 (47 applicable runtime pins), prior 196 exports/83 schemas, structural checks and independent shared-contract acceptance. No intent storage or execution authority is added.

The independently accepted [e4a mode boundary](docs/FIXTURE_RUNTIME_MODE.md) passed 1103 final-source full-suite tests (335.54 s), 52 new mode tests and 159 combined control/mode/format/capacity/empty-owner tests. Locked sync, Ruff lint/format, both mypy modes (89 files), wheel/sdist, a source-external installed-wheel two-mode lifecycle/reopen/original-replay/refusal smoke with 47 exact runtime pins, prior 196 exports/83 schemas, structural checks and independent risk acceptance passed. Fixture mode remains a standalone data-journal identity; e4b-d execution integration is open.

The independently accepted [e3b preparation context](docs/FIXTURE_TASK_PREPARATION.md) passed 1035 full-suite tests on unchanged production source and 59 final focused tests after test-only boundary additions. Locked sync, Ruff lint/format, both mypy modes (88 files), wheel/sdist, source-external exact-lock installed-wheel history/lease/reopen smoke at selected revisions 1/2 (47 applicable runtime pins), preservation of all 196 prior exports/83 schemas, ASCII/local-link/diff and independent risk acceptance passed. Preparation creates configuration and an immutable binding only; e4 dispatch ownership and e5 transport remain open.

Earlier e1 production source passed 923 full-suite tests before final test-only ASCII escapes and one strengthened assertion. Final focused e1 tests (8), Ruff lint/format and both mypy modes (79 files) passed after that delta; independent review accepted this bounded evidence reuse. Wheel/sdist and a source-external isolated contract smoke passed with 55 applicable locked packages matched. All 68 prior public schemas and 147 exports were preserved, adding one model/export. A stopped redundant rerun is not a full-suite result. The accepted operator has 24 focused tests, local service 18 and empty-owner process 38. Coverage includes 29 local-owner primitive tests, standalone Runtime control-journal coverage, and five Runtime lifecycle contract tests, 81 fixture Task graph tests (with a whole-path crash matrix), two dependency-compatibility tests, 77 artifact-publication tests, 75 terminal Run projection tests, 108 Task closure-evidence tests, 52 closure-coordinator tests, M0-02 configuration/execution invariant tests, 43 M0-03 provider-contract tests, 15 SQLite configuration tests, 11 execution-store schema/history tests, 21 SQLite execution-store tests, 24 provider-invocation tests, 22 artifact-content tests, 14 fixture-evaluation tests, 10 scoped-history tests, 33 Task-journal tests, ten database-format identity tests across seven formats, six SQLite capacity-error tests, 43 offline Run graph tests, 25 fake-provider tests, seven M0-05 recovery tests, and launcher/bootstrap checks. Provider tests cover pinned identity/lineage, unsupported or unknown capabilities, distinct error causes, uncertain process/effect outcomes, independent quota/billing evidence, and incomplete or delayed event delivery. Execution tests cover scoped lineage, immutable records, chronology, approval expiry/binding/revocation, artifact references, and bounded canonical JSON validation including precision-loss rejection. The launcher integration test uses offline uv after locked sync, starts the real server on loopback, and checks SIGTERM shutdown. LangSmith tracing is disabled in tests and explicitly scoped off in the offline graph operation, including ambient tracing-context tests. Schemas record facts; they do not implement a full TaskStore, state transitions, authorization, result truth, content verification, recovery, provider isolation, or external-action enforcement. The separate SQLite execution backend provides per-Run journal/history persistence and exact artifact metadata lookup; the artifact-content store separately verifies stored byte identity. No external listener, provider call, or model call is opened by tests.

The [configuration store](docs/STORAGE.md) persists immutable project revisions and snapshots under project-scoped keys. Expected-head writes are atomic, exact retries are idempotent, rollback creates a new revision, and first-open/schema/record checks fail closed. Its caller supplies an explicit owned database path; importing the package or starting the bootstrap creates no store. It is synchronous and is not yet wired to HTTP/UI or Runtime.

The [Task journal](docs/TASK_STORAGE.md) holds one current record per explicit Project/Task key and immutable revision receipts. Atomic CAS, exact original replay, full scoped history validation, immutable Task inputs/policy digest and one selected Run have focused evidence. It supports active/waiting/recovering transitions and failure/cancellation before Run attachment. Since M1-04j, a RUNNING or RECOVERING Task with an attached Run can become COMPLETED, FAILED or CANCELLED only with [closure evidence](docs/TASK_CLOSURE.md): an exact terminal Run revision consistent with the retained invocation receipt and, where required, a bound report that the journal reads, verifies and decodes so the claimed outcome cannot differ from it. Reading a closed Task therefore requires the invocation and artifact-content stores to be supplied and available; closure-free chains need neither and serialize byte-identically to before. The journal does not recompute the comparison on reads; recomputation happens at publication and in the [closure coordinator](docs/TASK_CLOSURE_COORDINATOR.md). Per-Run Task copies may lag this authority; the journal neither executes providers nor reconciles those separate stores. Its explicit database is not created by the bootstrap.

The [execution store](docs/EXECUTION_STORAGE.md) persists immutable Run-bundle revisions and original write receipts under explicit Project/Task/Run keys. Atomic expected-head writes, exact replay after later revisions, pinned configuration checks, retained action facts, artifact history, concurrent writers and abrupt process-exit commit boundaries have focused evidence. The caller supplies separate execution and configuration stores; neither is created by the bootstrap. This is a synchronous per-Run projection, without a global current-Task index, graph reconciliation, Runtime or artifact-byte verification.

The [artifact-content store](docs/ARTIFACT_CONTENT.md) atomically retains complete artifact metadata and bytes under explicit Project/Task/Run/Artifact keys in another owned SQLite database. Exact retries preserve the original data; changed metadata or content conflicts. Reads check size, type, scoped identity and SHA-256 before returning bytes, including through prior-Run execution history. The default content bound is 1 MiB, the hard ceiling 16 MiB, and metadata is bounded to 16 KiB. Its owned locator is never opened as a path or URL. Callers persist bytes before publishing metadata into execution history; those stores are not atomically updated together. This establishes byte identity, not Task acceptance, and is not yet wired to the graph, Runtime or HTTP/UI.

F02 corrected the initial pre-release artifact application ID to `1096111176`, distinct from the offline graph. Artifact files with the former `1096111175` identity are rejected without migration or repair. Other database formats are unchanged; actual-header and cross-format refusal tests cover all five stores.

The [fixture evaluator](docs/TASK_EVALUATION.md) compares actual verified artifact bytes against explicit test-only digest/count expectations, with exactly one check per acceptance criterion and complete result coverage. It pins immutable Task inputs and complete plans, reads each distinct artifact once, and enforces 64 checks and a 16 MiB actual-byte budget before content reads. Its report outcome is computed; missing or corrupt evidence raises an error. It does not infer natural-language tests, publish evidence, change Task state or establish product acceptance.

The [publication coordinator](docs/ARTIFACT_PUBLICATION.md) saves caller-supplied bytes, appends the exact ArtifactRecord to the Task's selected Run and declares the Task reference, in that order, with eligibility rechecked on each CAS base. A Run with Attempts must already have RECEIVED invocations and a projected checkpoint, so publication cannot break the offline bridge's revision fence. Re-invocation with identical inputs completes after a crash or returns a verified no-op. The only validation path publishes a fixture evaluation report that is first recomputed against current verified evidence, in a versioned golden-pinned JSON byte format. Publication never changes Task or Run state, completes a Task, or authenticates a report; the three stores are not atomic together.

The [terminal Run projection](docs/RUN_TERMINAL_PROJECTION.md) maps the retained receipt of a settled one-Step, one-Attempt Run into terminal Attempt, Action, Step and Run records with one CAS write, rechecked on the exact base. It requires every Run artifact to be declared by the Task journal head, a terminated provider process, known effects consistent with retained action facts, and action times within the result window. Incomplete, UNKNOWN or unaccounted outcomes return NEEDS_RECONCILIATION without a write; contradictory evidence raises a typed error. Run COMPLETED means execution finished, not Task completion or acceptance; a provider quota error maps to Run FAILED in this slice. The Task journal is read, never written.

The [provider invocation journal](docs/PROVIDER_INVOCATIONS.md) retains one immutable complete request/action plan per scoped Attempt, a durable dispatch marker, and the full normalized adapter response. Exact retries reuse the original receipt; changed identities or response payloads conflict. Reads recheck stored Run/Attempt/action lineage, and incomplete or UNKNOWN responses remain unchanged. The caller supplies a separate database and ExecutionStore. These records do not execute a provider, grant authority, reconcile a graph, or accept a Task.

The [optional history ports](docs/HISTORY_LOOKUPS.md) expose an exact immutable Run write receipt by storage revision and the one complete invocation record for a Project/Task/Run/Attempt, without a caller-known request ID. They preserve original receipts and DISPATCHED/UNKNOWN/incomplete facts, validate retained lineage and never fall back to another scope. These reads do not implement current cross-store consistency or Task closure.

The [offline Run graph bridge](docs/OFFLINE_RUN_GRAPH.md) composes the three owned stores with a separate real SQLite checkpointer under a stable local kernel owner lock. It requires explicit fixture opt-in and test-only capability evidence before a new adapter call. Retained responses can repair a lagging graph and Run checkpoint reference without an adapter or another invocation; dispatched calls without a response remain unresolved. Completed and pending node-output identities are checked against the journal before projection. This implements checkpoint-reference projection only; business states, action records and timestamps stay unchanged. The separate fixture Task runner composes evaluation and artifact publication; Runtime Task dispatch and live execution remain open. The bootstrap exposes no new route or command.

The [test-only recovery experiment](docs/research/RECOVERY_PROTOTYPE.md) uses three separate disposable SQLite stores and a real LangGraph graph. It covers 12 before/after protocol commit points plus a committed pending-node-output crash, receipt reuse without another fake invocation, unresolved-effect waiting, conflicting-state rejection and current fake permission checks. It is excluded from the installed wheel and does not implement product TaskStore, Runtime, live authorization, concurrency or real-provider recovery.

The [fake adapter](docs/FAKE_PROVIDER.md) requires explicit fixture opt-in. Its request/capability and action binding checks precede simulated execution; cancellation and policy decisions are checked before effects, and policy defaults to denial. It has no native CLI, model, filesystem, network or credential access. These in-process tests do not prove a real provider enforcement boundary or Task acceptance.

The built wheel can be smoke-checked outside the checkout with:

```sh
source_root=$(pwd)
wheel_venv=$(mktemp -d /tmp/agent-harness-wheel-venv.XXXXXX)
uv venv --python 3.13.12 "$wheel_venv"
uv pip install --python "$wheel_venv/bin/python" --no-deps dist/agent_harness-0.1.0.dev0-py3-none-any.whl
cd /tmp
env -u PYTHONPATH -u PYTHONHOME "$wheel_venv/bin/python" -I -c 'import sys; from pathlib import Path; import agent_harness; p = Path(agent_harness.__file__).resolve(); source = Path(sys.argv[1]).resolve(); prefix = Path(sys.prefix).resolve(); assert "site-packages" in str(p), p; assert prefix in p.parents, p; assert source not in p.parents, p; print(p)' "$source_root"
```

This verifies source-independent package discovery, not production behavior. Current open gates and required live-provider evidence are listed in the specification and architecture decisions.

Never commit credentials, CLI homes, Runtime databases, logs, or private account data. Store secret references in configuration. An ordinary quota refresh must not secretly start a model turn, and a reset timestamp alone does not prove renewed availability.

The earlier sibling `codex-agent-control-plane` project is reference-only. Its code, configuration, architecture, and Runtime data must not be copied into this repository.

## Operating the Product runtime

Operating notes updated 2026-11-27. Commands below are instructions and are not executed by this README update. Live Task and post-reboot recovery evidence is recorded in [MASTER_PLAN sections 371-377](docs/MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25); it does not establish full live isolation or M2 acceptance. `<...>` marks values you supply.

### Setup and local UI

- Start with `./launcher.sh` (flags: [Setup, running, and verification](#setup-running-and-verification)). The launcher starts no Runtime.
  For the display-title upgrade, stop the existing Product owner and update
  the Control Plane and owner code together before queueing titled Tasks.
  Pre-title binaries cannot decode records containing the new field.
- Create an empty Product infrastructure root with `uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-runtime-provision`. This is absent-target-only, creates no manifest or catalog records, and returns `ready_for_start: false`; it does not activate a Role or start a provider.
- Stage a roleless Project with `project-save`, then record its explicit repository settings with `product-repository-save`; both have readback commands. Repository save uses catalog CAS and requires the already provisioned root and matching Runtime identity. It does not inspect the checkout, add a Role/Agent/profile, create a snapshot/manifest, or make the root start-ready. See [the operator staging steps](docs/LOCAL_OPERATOR.md#staging-a-project-and-repository).
- Provider settings, Developer policies, Agents and Profile enable have operator commands (`product-provider-settings-save`, `product-provider-policy-add`, `product-agent-save`, `product-profile-enable`); `product-repository-save` also creates the Project directories. Settings and policy commands refuse executables that recovery capsule capture would refuse. See [the operator commands](docs/LOCAL_OPERATOR.md#provider-settings-developer-policies-agents-and-profile-enable).
- Stage an inactive Product Profile with `product-profile-stage` and read it with `product-profile-read`. The operation requires a disabled, no-credit, no-credential record, persists only the catalog row, and neither creates nor inspects the referenced profile home. It does not add an Agent or enable Product startup.
- Inspect one Product Project's preparation facts with `product-preparation-status`. It reports catalog,
  repository, selected Profile and manifest facts without exposing credential references or inspecting
  profile homes. Snapshot discovery remains unchecked. Its startup-readiness field is always
  `NOT_ASSESSED`; only Product startup validation can determine whether START will succeed.
- Save/read a Product Runtime manifest with `product-manifest-save/read`. Save requires existing enabled Project/Role bindings and a latest approved PRODUCT Role, publishes only when the manifest is absent, and does not write catalog approval or provider state. Product START still validates the complete Runtime resources.
- Build/read a Product snapshot with `product-snapshot-build/read` from explicit existing Agent IDs and global instructions. The selected Agents must use approved PRODUCT Roles and already-enabled Profiles. Developer policy pinning requires an explicit expected digest matching the exact Project/snapshot policy in safely read provider settings; omission never silently pins. The settings observation and snapshot writes are not atomic, so a concurrent settings change can leave the explicitly requested historical digest in the snapshot. The runtime Developer grant gate refuses absent or changed current digests, and the pinned live composition now wires it ([MASTER_PLAN section 363](docs/MASTER_PLAN.md#363-m2-pinned-live-codex-composition-derives-developer-controls-2026-11-25)). The response includes only the digest, not policy content, and creates no grants or Role activation. Build may update the Project's enabled Role/Agent revision and records immutable provenance; it does not enable Profiles, approve Roles, access authentication, or start providers. An interrupted multi-store write can need an exact retry, and changed Project/catalog facts can block reuse of the same snapshot ID.
- For a newly prepared Product root, configure its Project/repository/approved Role/Agent catalog, Product snapshot and manifest before startup. Once complete, pass `--product-state-root`, `--product-runtime-id` and `--product-snapshot-binding` for the existing Product root, then open `/ui/?mode=product`. Product roots are not repaired or migrated.
- The Runtime page appears only in Product mode and provides status and explicit START/STOP controls. The Codex profiles page (Product mode) can read a profile's login file, run the non-turn check, show the login command and disable a profile; credit use can only be turned off ([MASTER_PLAN section 362](docs/MASTER_PLAN.md#362-m2-u2-codex-profile-account-operations-2026-11-25)). It can also re-enable a disabled profile only when its credential is ELIGIBLE and show the latest stored quota observation labeled by origin ([section 364](docs/MASTER_PLAN.md#364-m2-u2-quota-observation-re-enable-and-account-bucket-display-2026-11-25)). It can add a disabled profile whose login runs in your terminal ([section 366](docs/MASTER_PLAN.md#366-m2-u2-create-disabled-codex-profile-2026-11-25)).

### Provisioning a Codex profile (owner only)

1. Log in once in a terminal. The Harness never logs in:
   `env -i CODEX_HOME=<profiles-root>/<profile>/codex <codex-binary> login`
   `<codex-binary>` is the owner-configured absolute Codex path (the `codex_binary` provider setting, also given to `verify` as `--codex-binary`); `python -I -m agent_harness.control_plane.operator codex-profile --help` prints these steps.
2. Observe the auth file:
   `uv run --locked python -I -m agent_harness.control_plane.operator codex-profile observe <profile> --profiles-root <profiles-root>`
3. Verify with the same form and `verify`. This is a live provider call (App Server `initialize`, `config/read`, `account/read`, `account/rateLimits/read`; no thread, no model turn). Only the owner runs it, and only when authorized.

Each command prints one JSON line. Exit 0 is OK, 7 is REFUSED (including PROFILE_BUSY), 5 is ERROR.

States: ABSENT (no auth file), PRESENT_UNVERIFIED (file observed, not verified), ELIGIBLE (verified; the only state the use gate accepts), QUARANTINED (use refused until `observe` clears it).

- `observe` never sets ELIGIBLE and refuses an ELIGIBLE profile. It moves QUARANTINED to ABSENT or PRESENT_UNVERIFIED.
- `verify` runs only from PRESENT_UNVERIFIED or ELIGIBLE. SUCCESS gives ELIGIBLE. UNAUTHORIZED, MALFORMED, BILLING_UNKNOWN and AMBIGUOUS quarantine. FAILED and UNSUPPORTED leave PRESENT_UNVERIFIED. The CLI and Product API verify responses report `observed_billing` alongside `observed_cli_version` as `SUBSCRIPTION_INCLUDED`, `METERED`, `UNKNOWN`, or `NOT_OBSERVED` when no quota observation completed.
- A token refresh made by the Harness's own use (Task, quota or `verify`) keeps an ELIGIBLE profile ELIGIBLE with the new auth-file identity. A foreign or unsafe change to auth.json, or an account-hash mismatch, quarantines it.

### Owner START, STOP and recovery

- Operator: `uv run --locked python -I -m agent_harness.control_plane.operator --state-root <absolute owned root> --runtime-id runtime.main <operation> [--input request.json]`. Configuration and empty-owner operations are `project-save`, `project-read`, `project-latest`, `snapshot-save`, `snapshot-read`, `runtime-start`, `runtime-stop`, and `runtime-inspect`. Product catalog operations are `product-repository-save`, `product-repository-read`, `product-profile-stage`, `product-profile-read`, `product-profile-enable`, `product-provider-settings-save`, `product-provider-policy-add`, `product-agent-save`, `product-preparation-status`, `product-manifest-save`, `product-manifest-read`, `product-snapshot-build`, and `product-snapshot-read`; Product owner operations are `product-runtime-start`, `product-runtime-stop`, `product-runtime-inspect`, and `product-attempt-reconcile`. Exit codes are listed in [docs/LOCAL_OPERATOR.md](docs/LOCAL_OPERATOR.md).
- `runtime-start` and `runtime-stop` take `--input` with `{"command": ...}`, a RuntimeCommand carrying `command_id`, `runtime_id`, `actor_ref`, `operation`, `target_generation`, `requested_at` and `deadline`. START uses the current last generation (0 on a new root); the owner becomes last + 1. STOP uses the owner's generation.
- A failed or absent response does not prove the command did not persist. Retry only with the same immutable request. An unresolved START can launch an owner candidate on retry.
- `runtime-inspect` is a non-atomic observation of owner, process, lock and `recovery_only`.
- `runtime-start` and `runtime-stop` operate only the empty owner (`agent_harness.runtime.empty_owner`), which executes no Task. A scratch-root round trip with no provider call gave owner generation 1 RUNNING, then STOPPED with the lock AVAILABLE.
- `product-runtime-start`, `product-runtime-stop`, and `product-runtime-inspect` operate the existing Product Runtime resources. Product START defaults to `FIXED_FAKE_V1`; only `product-runtime-start --live-codex` selects the pinned Codex binary and `CODEX_PROCESS_BOUND_V1`. Product START/STOP require an immutable RuntimeCommand request. Inspect first to obtain `last_generation` for START or the current owner generation for STOP. If a command response is absent or unresolved, retry only the exact same request and selector. The child's stderr for each START is appended to `<state root>/child-logs/<command_id>.log` (mode 0600 in a 0700 directory); a failed child writes a bounded `Type: message` diagnostic there, `product-runtime-start` reports `child_log_path` with the last diagnostic lines when the child exited non-zero, and `product-runtime-inspect` reports `child_log_path` for the current START. This provides an operator path; it does not grant live-use authorization or establish recovery acceptance.
- Fixture owner: with `--fixture-root`, `POST /api/v1/runtime/start` and `/stop` launch the test-only fixture owner with the fake provider. Scenarios are SUCCESS, HOLD, UNSAFE_ACTION and PROVIDER_AUTH_ERROR. Output is fixture data, not product evidence.
- Pinned live composition: `product-runtime-start --live-codex` is an explicit operator selection of `ProductLiveCodexComposition` (`src/agent_harness/runtime/product_live_composition.py`). It accepts only the owner-configured Codex binary from the retained provider settings, resolved once to its real path. Live START remains separately gated by live-admission and authorization requirements.
- Product START/STOP are available in the Runtime UI and Product API. START requires an explicit execution basis: Fixed fake is the default; Codex live is separately labeled and confirmed. The API preserves exact RuntimeCommand IDs and command bodies for safe retries. This offline controller integration does not prove live provider behavior, recovery acceptance, or M2 acceptance.
- `product-attempt-reconcile` takes `{"project_id":"...","task_id":"...","run_id":"...","attempt_id":"...","reason":"..."}`. Product Task details and the API offer the same explicit decision for a displayed UNKNOWN Attempt. The Run ID is checked again under the owner lock before any mutation, so a stale detail view cannot target a later Run with a colliding Attempt ID. The operation requires a cleanly STOPPED Product owner and an absent or different-identity owner process. FIXED_FAKE_V1 uses its no-provider-process boundary; CODEX_PROCESS_BOUND_V1 requires fresh exact process-use evidence that the selected invocation scope is PROVEN_EMPTY. An active or unknown process scope is refused without stopping it. The Attempt's process use may belong to any earlier owner generation; the command finds it by invocation key. When that generation ran in an earlier host boot (its owner record has a different boot ID than the current one), no process scope can exist and the Attempt is accepted without re-observing the manager cgroup; an unknown boot ID keeps the fresh-observation requirement. Reconciliation records FAILED with effects UNKNOWN, keeps the Task RECOVERING, and never calls `run()` or starts/resumes a Task.
- Recovery: no operator or API command clears `recovery_only` or reconciles an earlier Runtime generation. If `recovery_only` is `true`, do not treat the Runtime as clean.

### Tasks through the UI and API (Product)

Product routes under `/api/v1/product`:

- `POST /projects/{project_id}/tasks` queues a submission and returns 202 with a receipt. The receipt is not a Task outcome.
- `GET /projects/{project_id}/tasks` and `GET /projects/{project_id}/tasks/{task_id}` read current Task records.
- `POST .../tasks/{task_id}/cancel` and `POST .../tasks/{task_id}/resume` record a durable request (202). Neither changes Task state nor dispatches. Resume waits for the next START.
- `POST .../tasks/{task_id}/attempts/{attempt_id}/reconcile` records an explicit decision for an UNKNOWN Attempt in the exact current Run. The request requires `run_id` and a non-empty `reason`; the owner must be cleanly STOPPED and process-bound use must have fresh empty-scope proof. It leaves the Task RECOVERING with effects UNKNOWN and does not dispatch.
- `GET .../tasks/{task_id}/review-report?run_id=&artifact_id=&sha256=` and `GET .../tasks/{task_id}/artifacts/{artifact_id}` return verified content only.
- `POST .../tasks/{task_id}/review` records APPROVED or REJECTED for one exact result (artifact ID and SHA-256) and returns after closure is verified. It never dispatches. A rejected review closes the Task as FAILED.

The Tasks page in `/ui/?mode=product` offers the same actions, including the review report and approve or reject. A queued Product submission is not dispatched until an operator explicitly starts the Product owner. Fixture Tasks (`POST /api/v1/projects/{project_id}/tasks` with a `scenario`) need an explicit fixture START and use only the fake provider.

### Owner walkthrough: one live Task with review

1. Get `<last_generation>` from `product-runtime-inspect`. Create the START request with `scripts/live/make_command.py START runtime.main <command_id> <last_generation> start.json`, then start the live owner with `python -I -m agent_harness.control_plane.operator --state-root <root> --runtime-id runtime.main product-runtime-start --live-codex --input start.json`.
2. Run `./launcher.sh --port <free port> --product-state-root <root> --product-runtime-id runtime.main --product-snapshot-binding <project>:<revision>:<snapshot>` and open `/ui/?mode=product`. The binding must name the current Project revision and a snapshot that pins a Developer Agent and a Reviewer/Tester Agent.
3. On the Tasks page, queue a Task with a goal, acceptance criteria, and optional constraints.
4. The owner dispatches the Task: the Developer edits the Task workspace and runs the pinned checks, then the Reviewer/Tester reviews the result read-only and runs the checks itself. After the review rounds, the Task shows WAITING FOR APPROVAL.
5. In Task details, select **Show verdict** under **Reviewer/Tester verdicts** to see the verdict for each round. A `REJECT` returns the Task to the Developer for a bounded rework round before owner review.
6. Open the published report and approve or reject it. Approval completes the Task, and the operator can then merge the result branch.
7. Create a STOP request for the current owner generation with `scripts/live/make_command.py STOP runtime.main <command_id> <owner_generation> stop.json`, then stop the owner with `python -I -m agent_harness.control_plane.operator --state-root <root> --runtime-id runtime.main product-runtime-stop --input stop.json`. See the [live helper scripts](scripts/live/README.md).

### Unknown effects and RECOVERING

- If a provider effect's outcome is unknown (an invocation was dispatched without a receipt), the Attempt is parked UNKNOWN and the Task is RECOVERING. The runner never replays a dispatched invocation.
- RECOVERING means the Task must not be retried by the owner; it waits for an explicit decision. Product Task details and the `product-attempt-reconcile` operator path accept one exact project, Task, Run, Attempt and user reason. The Product owner must be cleanly STOPPED. For a process-bound owner, reconciliation checks fresh exact process-use evidence and refuses an active or unknown scope without stopping it. The recorded outcome is FAILED with effects UNKNOWN; the Task remains RECOVERING, and the operation does not call `run()` or dispatch. A later, separate Product owner START may process eligible work under the existing runner rules. See [the exact reconciliation checks](docs/MASTER_PLAN.md#397-product-task-uiapi-exact-unknown-attempt-reconciliation-2026-11-28).
- Details: [docs/PRODUCT_RUNNER.md](docs/PRODUCT_RUNNER.md) and [docs/PRODUCT_RUNTIME_RECOVERY_PROTOCOL.md](docs/PRODUCT_RUNTIME_RECOVERY_PROTOCOL.md).

### Current limits

- First live Product Tasks ran on 2026-11-25 (owner-authorized, profile `codex-home`): the Developer completed one documentation Task through the pinned `CODEX_PROCESS_BOUND_V1` owner ([MASTER_PLAN section 371](docs/MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25)). Since 2026-11-26, `harness_read_file` reads files in line windows using `start_line` and `max_lines` (up to 1000 lines or about 48 KiB per call), and `harness_replace_in_file` edits by exact replacement only when the old text occurs exactly once, as demonstrated by a live Developer Task that edited a bullet near line 1169 of this README. The Developer's command policy runs `syntax-check`, `ascii-check`, `ruff-check` and `mypy-check` in the command sandbox, where ruff and mypy come from an owner toolchain directory mounted read-only and allowed only under `~/.local/share/agent-harness/runtimes/` or `/opt/` (see the [provider-runtime configuration protocol](docs/PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md)). The Developer policy excludes pytest, so tests run at review ([MASTER_PLAN section 374](docs/MASTER_PLAN.md#374-developer-checks-with-ruff-and-mypy-and-developer-tasks-13-to-15-2026-11-26)).
- Developer v1 is activated in the local Product catalog. Reviewer/Tester v1 has been active in the same catalog since 2026-11-26 by owner-delegated decision. An explicit Developer fixture policy and disposable ledger can reach Codex settings only through private in-process `ProductOfflineComposition` startup. The subprocess owner entry point reconstructs default settings and does not transport these offline fixtures. The pinned live composition derives Developer controls from pinned resources ([MASTER_PLAN section 363](docs/MASTER_PLAN.md#363-m2-pinned-live-codex-composition-derives-developer-controls-2026-11-25)). Codex admission in the live composition fails closed and admits only the Developer and Reviewer/Tester with their respective pinned policies. After a Developer result, the runner hands off to the Reviewer/Tester Agent, which uses a read-only mediated Codex session with only `harness_list_files`, `harness_read_file`, and `harness_run_command`. Pinned checks run in the CommandSandbox on a disposable read-only copy. The Agent returns a JSON verdict (`APPROVE` or `REJECT`) with findings, and the Task then waits for the owner's review. See the [Reviewer/Tester Role definition](docs/roles/reviewer-tester.md).
- Quota: the latest read-only observation per profile is stored from Check login or a runner observation, labeled by origin, with display-only freshness; with no valid observation it is UNKNOWN ([MASTER_PLAN sections 364](docs/MASTER_PLAN.md#364-m2-u2-quota-observation-re-enable-and-account-bucket-display-2026-11-25) and [365](docs/MASTER_PLAN.md#365-m2-u2-runner-quota-observation-persistence-2026-11-25)).
- Credit use is off. `allow_credit_use` is displayed, but its control is disabled; the offline subscription-only turn guard exists, paid-credit opt-in/enforcement is not implemented, and live billing assurance is unverified. METERED, UNKNOWN, and credit-holding profiles stay ineligible.
- `POST /api/v1/product/codex/profiles/{profile_id}/remove` retires a profile in the Product catalog before cleanup, preserves Agent and snapshot history references, and removes only the local `auth.json` when safely identified. Connections requires confirmation, reports REMOVED and INCOMPLETE distinctly, and allows incomplete cleanup to be retried. Product dispatch stays disabled; remote account/session revocation and paid credit use are unsupported. Standalone `codex-profile` observe/verify commands do not consult retirement, but cannot re-enable Product dispatch. No live account or credential action was performed. See [MASTER_PLAN sections 386-387](docs/MASTER_PLAN.md#386-local-codex-profile-retirement-2026-11-27).
- Runner limits: `max_steps_per_run` defaults to 4. A Task whose pinned snapshot contains a Reviewer/Tester Agent gets effective minimums of 6 Steps and 8 model turns for the bounded workflow; the stored Project settings are unchanged. Tasks without that Agent keep their configured limits.
- Further reading: [M2 delivery plan, card M2-U3](docs/M2_DELIVERY_PLAN.md), [Codex credential provisioning protocol](docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md), [Reviewer/Tester role](docs/roles/reviewer-tester.md), [Developer control handoff](docs/DEVELOPER_CONTROL_HANDOFF.md).

## Keep this README current

Update this file in the same change whenever implementation status, setup/run/test commands, supported versions or providers, configuration, architecture, accepted workflow, release scope, or essential UI behavior changes. Keep the overview useful to both a human reader and a newly arriving development agent.

Link to detailed documents instead of duplicating their full content. Keep factual status, accepted requirements, proposals, and verified behavior distinct. A change is not complete when it leaves this entry point materially out of date.
