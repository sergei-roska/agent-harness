# Proposed RUNNING quota observation retry protocol

Status: the bounded protocol direction passed independent review on 2026-11-10. Detailed account
binding, storage compatibility, and provider enforcement contracts and implementation remain open.
This document does not establish live-provider execution or M2 acceptance.

Note 2026-11-12 (scope of storage statements): for R1 the round marker, its genesis and the
Attempt account binding are stored in the same-file companion tables `run_failover`,
`attempt_bindings` and `write_companions` of the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md),
not as `ExecutionBundle` fields. Wherever this document says "in the ExecutionBundle" or "the
Run CAS", read the v2-lite mechanics (store-built genesis row, round compare-and-swap, bundle-write
companion). The v2-lite document is pending independent review and grants no authority.

## Problem and scope

The accepted quota-wait protocol handles failed quota observations for Tasks already in
`WAITING_FOR_QUOTA`. It intentionally creates no retry record for other Task states. The M2-R1
owner trace exposed a separate path while the Task is `RUNNING`:

1. A completed Attempt has a retained `VERIFIED_QUOTA` result.
2. `ProductRunner._finish_attempt` projects the failed Attempt and returns its ID as
   `_Next.fresh_failure` (`product_runner.py:3113-3115`).
3. `_run_locked` passes that ID to `_plan_after_failure` through a local `fresh` value
   (`product_runner.py:2324-2366`). The first selection excludes the failed profile and account
   (`product_runner.py:2609-2611`).
4. If another candidate's quota observation fails, `_observation_failed` returns
   `OBSERVATION_FAILED` without retry storage because the Task is `RUNNING`
   (`product_runner.py:2786-2802`). The Task remains discoverable in the RUNNABLE lane.
5. A later owner turn invokes `run()` again. `fresh` starts as `None`, so the failed profile is no
   longer excluded; a fresh `AVAILABLE` reading can select it (`product_scheduler.py:338-360`,
   `product_runner.py:2318-2367,2609`).

This observation failure is not proof of exhaustion. It must not be converted into
`WAITING_FOR_QUOTA`. The protocol bounds repeated automatic observations while retaining the
verified quota failure as a durable failover constraint. It also covers a failed initial selection
before any Attempt and observer failures during provider-failure retry planning.

## Required behavior

- A Task remains `RUNNING` when a fresh observer read is failed, unresolved, or otherwise unusable.
  No quota wait or reset evidence is written from that result.
- A confirmed quota failure remains visible through its retained Attempt and invocation evidence
  after the local `fresh_failure` variable is lost or the owner restarts.
- An automatic owner visit before its durable retry time performs no quota observation and starts
  no Attempt. A due visit performs fresh observations under current live restrictions.
- A quota-failed account bucket cannot be selected again in the current `RUNNING` failover round
  without a due fresh observation of that exact bucket, including across owner restarts. A reset
  timestamp, elapsed timer, missing index, or old AVAILABLE reading never authorizes dispatch.
- A due fresh AVAILABLE observation may make that account eligible again, subject to the exact
  account identity binding, pinned Profile match, live Role/Profile restrictions, Spending Guard
  and normal dispatch gates.
- Both automatic due visits and explicit resumes from `WAITING_FOR_QUOTA` remain in that state
  while quota is re-observed. Failed or UNKNOWN observations update the accepted v1 observer-retry
  schedule; confirmed EXHAUSTED observations update QuotaWait and clear observer-retry. Publish
  `RUNNING` only after a fresh observation establishes an eligible bucket.
- If the fresh round confirms all configured eligible buckets are exhausted, keep the existing
  `WAITING_FOR_QUOTA` transition and normal QuotaWait behavior. Unknown or failed observations do not
  satisfy this condition.
- `RECOVERING`, cancellation, approval, terminal closure, owner generation fencing, and invocation
  no-blind-replay rules remain ahead of this scheduling policy.

## Durable authority and identity

Task identity is the composite `(project_id, task_id)`. The current TaskStore head is authoritative
for Task state and current Run scope. The ExecutionStore bundle is authoritative for the exact
Run, Step, Attempt, account binding, and observation-round state. The invocation record and
retained receipt are authoritative for the Attempt failure class. `failure_class()` classifies
`VERIFIED_QUOTA` or an `EXHAUSTED` receipt as `QUOTA` (`product_runner_rules.py:157-167`). An index
may be rebuildable, but is never authoritative for first-use, timing, exclusion,
observation, authorization, or dispatch.

Before the first automatic quota observer for a Run, atomically commit an initial-selection round
marker in that Run's ExecutionBundle. This applies even when the Run has no Attempt yet:
`INITIAL_SELECTION` is a real expected round, not evidence inferred from an absent Attempt. The
Run initialization write must establish this expectation before owner discovery can call an
observer. If TaskStore says a Run is active but its bundle or marker is absent, corrupt, or
identity-mismatched, automatic work is ambiguous and fails closed. Never treat absence as first
use.

TaskStore and ExecutionStore have no cross-store transaction. Run creation must use explicit
creation/reconciliation ordering: create the Run and initial marker in ExecutionStore first, then
publish the TaskStore RUNNING head that makes it discoverable. A crash before publication leaves
an unreferenced bundle for scoped orphan reconciliation; it must not be dispatched. A crash or
lost acknowledgment after publication is resolved by reading the exact Task head and matching
Run bundle/marker. If one side is missing or mismatched, block and reconcile; do not create a
replacement marker or infer first use. Tests must inject crashes and lost acknowledgments on both
sides of this publication boundary.

### Missing historical account evidence

An `AttemptRecord` currently retains `profile_id`, but not the account bucket identity that was used
when the Attempt was selected. `account_key()` consults the current mutable Catalog
`account_id_sha256`, then the pinned Profile `shared_quota_id`, then the profile ID
(`product_runner_select.py:42-51`). A later Catalog lookup cannot prove what account binding
applied to a past Attempt, because `account_id_sha256` is not part of the immutable Profile
definition (`product_catalog.py:133-146`). Therefore an implementation must not reconstruct a
historical failed account from today's Catalog and call it an exact fact.

Before enabling cross-profile automatic exclusion, add a durable, typed account-binding fact to the
Attempt's first ExecutionStore write. It must capture the selector's canonical catalog bucket key,
the provider-observed account hash, and the Catalog profile settings revision used for selection.
This is descriptive evidence, not permission. Revalidate the exact pinned Profile and live Role,
Profile, and settings restrictions before every later Attempt. The current Codex adapter checks
that an authenticated ChatGPT account exists, but does not compare its identity with the selector's
account hash at launch (`providers/codex/adapter.py:1112-1124,1224-1255,1294-1323,1390-1443`).
Therefore the current adapter does not satisfy this required binding.

The provider-launch contract must carry the expected account hash and Catalog settings revision
across the owner-to-child handoff. In the child, immediately before `thread/start` and again
immediately before the actual `turn/start` send boundary, obtain a fresh identity from the same
provider process/auth context and compare it with the Attempt binding. Revalidate the current
Catalog revision and live restrictions at that boundary as well. Missing identity, missing expected
binding, changed revision, or mismatch is a typed pre-dispatch refusal: do not send `turn/start`,
do not classify it as quota/provider failure, and do not dispatch under a possibly different or
shared account. Parent-side validation alone is insufficient because the child owns the actual
app-server connection. Until a supported child identity check and handoff contract are implemented
and independently verified, cross-profile automatic dispatch is gated off. Never fabricate an
account hash from a profile ID.

The quota classification still comes only from the durable Attempt invocation receipt. A Run round
whose `trigger_attempt_id` does not resolve to that exact failed Attempt and matching `QUOTA`
classification has no exclusion authority. If the current Task/Run has advanced past the trigger,
the round is stale and cannot delay recovery of a newer open Attempt.

### Attempt history authority gap

Independent source review and a disposable model/preservation probe on 2026-11-11 found that
`ExecutionBundle` does not enforce Attempt tuple order or retention across Run revisions. The
SQLite ExecutionStore preservation validator checks other retained facts but permits a previously
recorded Attempt to be removed or reordered. Runner append order is therefore not an authoritative
latest-Attempt guarantee for every currently valid history. `failure_class()` also maps a missing or
unsettled invocation to PROVIDER; that fallback is not evidence of a settled provider failure.

Do not implement a tail-only quota containment guard as if those invariants existed. Scanning only
the current head cannot detect a removed Attempt, and treating every retained older quota failure as
active would incorrectly block some supported wait-resume and provider-retry flows. The existing
exact-revision history API reloads the full Run history for each lookup; an unbounded per-revision
scan is not a safe scheduler design. Define and independently review bounded history authority,
identity, transition and invocation-settlement checks before using history for automatic failover
or claiming a durable latest failure. The independently reviewed [bounded Attempt history authority
protocol](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md) defines canonical Product genesis, current-head
and exact-revision reads, settled invocation linkage, and a separate reconciliation basis. It grants
no implementation or dispatch authority. This finding does not authorize a migration or establish
an authenticated historical baseline. Current live-use restrictions remain in force.

## Retry round state

Note 2026-11-12: the round is persisted in `run_failover.round_json` with its own `round_version`
compare-and-swap; round-only updates create no bundle revision, and a transition that settles or
creates an Attempt rides the bundle write. See the v2-lite "Round compare-and-swap" and "Writer
rules" sections. The round fields and lifecycle below are unchanged, except that the v2-lite review adds a fifth
trigger kind, `NOT_STARTED_RETRY` (no quota claim, no cross-visit account exclusion), and requires
every Attempt-introducing or Attempt-terminalizing bundle write to carry a round transition.

Store failover round state in a versioned `QuotaObservationRound` field in the per-Run
ExecutionBundle, updated with the existing Run compare-and-swap. Do not use a separate file as the
source of truth: a missing index cannot distinguish first use from deletion, partial creation, or
lost acknowledgment. An optional index may be used only if validated against the Run bundle on
every use. If retained, it uses the existing retry directory and a distinct suffix:

```text
<state_root>/runner-quota-observation-retries/projects/<project_id>/<task_id>.failover.json
```

The ExecutionBundle round field is committed before any observer call and remains authoritative
through retries and crashes. Its CAS revision and Run identity prevent concurrent reservations.
The existing wait retry file remains unchanged and keeps its accepted WAITING_FOR_QUOTA meaning.
If an optional index is used, validate Project and Task IDs, regular-file type, symlink refusal,
bounded canonical ASCII JSON, owner-only mode, identity fields and aware UTC timestamps; install
atomically with write, flush, file fsync, replace, and parent-directory fsync, matching
`QuotaObservationRetryRegistry` (`product_runner_waits.py:203-321`). Missing, malformed,
unreadable, identity-mismatched or unsupported-version Run evidence blocks automatic
observer/dispatch work and reports bounded `OBSERVATION_FAILED` or `RunnerBlocked`; it never
resets back-off or creates a first-use marker.

The Run marker binds:

- `project_id`, `task_id`, current `run_id` and snapshot identity;
- trigger kind: `INITIAL_SELECTION`, `VERIFIED_QUOTA`, `PROVIDER_RETRY`, or `WAIT_RESUME`;
- `trigger_attempt_id` and profile/account binding for Attempt-bound triggers. They are absent
  for `INITIAL_SELECTION`; `WAIT_RESUME` binds the exact prior Run, QuotaWait identity, and latest
  settled Attempt ID when one exists. Its mode is `AUTOMATIC_DUE` with the current owner generation
  and no request ID, or `EXPLICIT` with the exact retained resume request ID;
- a successor `INITIAL_SELECTION` never represents an existing Attempt. Any existing Attempt is
  represented by its own `VERIFIED_QUOTA` or `PROVIDER_RETRY` context;
- monotone observation failure count, last failure time, next retry time, and reservation ID;
  phase `NEEDED`, `IN_PROGRESS`, `SCHEDULED`, or `RESOLVED`;
- a bounded record format/version and no provider output, credentials, paths, or exception text.

`VERIFIED_QUOTA` stores the exact Attempt/account binding above. `PROVIDER_RETRY` is tied to the
exact failed provider Attempt but carries no quota-exhaustion claim. `INITIAL_SELECTION` contains no
failed profile and excludes no account. `WAIT_RESUME` is a separate context, bound to the prior
Run/Attempt and QuotaWait identity. An automatic due visit is bound to the current owner generation
and has no user request ID; an explicit resume is bound to its exact retained request. Failed or
UNKNOWN observation updates the accepted v1 observer-retry schedule. Confirmed EXHAUSTED updates
QuotaWait and clears observer-retry, while Task remains `WAITING_FOR_QUOTA`. `WAIT_RESUME` never
uses the RUNNING retry counter or makes the Task runnable. The other three contexts use the bounded
RUNNING observation back-off; counts are positive, bounded for arithmetic and monotonically
increase without clock rollback.

Round lifecycle is durable in the Run bundle. `NEEDED` means this exact trigger requires an
observation round before forward selection. Before calling the observer, CAS it to `IN_PROGRESS`
with a reservation ID and future fallback. A failed or unresolved round becomes `SCHEDULED` with
the next time. `RESOLVED` is a retained context tombstone: its trigger and outcome are consumed and
it is never deleted while the Run is active. The bundle holds the current round and a
`last_resolved` tombstone. In one CAS, a transition records the prior round as `RESOLVED` in
`last_resolved` and installs any successor as current `NEEDED`; this prevents a missing value from
being mistaken for first use without losing the successor reservation. Exact older trigger facts
remain in Run history.

Every transition that can require another observation installs that successor atomically with its
Run fact. Settling an Attempt and establishing its quota/provider retry context must be one
ExecutionBundle CAS. Creating a new Attempt and consuming the prior selection round must be one
CAS. A terminal Attempt with no retry leaves the round `RESOLVED`. Recovery always resolves an open
Attempt before forward work. TaskStore projection remains separate: keep the current Run marker
unchanged or `RESOLVED` until its idempotent TaskStore projection is confirmed. Do not clear it to
bridge a TaskStore write.

When a RUNNING round confirms exhaustion, first persist the existing QuotaWait and then transition
TaskStore to `WAITING_FOR_QUOTA` under the existing protocol. Keep the Run's `RESOLVED` tombstone
through both writes. If the process stops between them, a RUNNING Task with a resolved exhaustion
outcome completes the idempotent TaskStore projection; it must not repeat the observer.

A quota-wait observation has a distinct `WAIT_RESUME` context for both automatic due visits and
explicit resumes. Keep TaskStore `WAITING_FOR_QUOTA`. Bind the marker to the prior Run, exact
QuotaWait identity, and latest settled Attempt when present. An automatic due visit records the
current owner generation and no user request ID. An explicit resume records the exact retained
resume request ID. The owner consults the existing v1 QuotaWait retry schedule, commits an
`IN_PROGRESS` reservation in the Run bundle, then performs a fresh quota round while the Task
remains waiting. A failed or UNKNOWN result keeps the Task waiting and updates the v1
observer-retry schedule using its accepted back-off rules. A confirmed EXHAUSTED result updates
QuotaWait and clears observer-retry, also keeping the Task waiting. None of these outcomes
publishes RUNNING or creates a RUNNING retry context.

Only a fresh result with an eligible bucket may authorize the TaskStore projection. First CAS the
Run bundle to retain `WAIT_RESUME` as `RESOLVED` and install a distinct successor
`INITIAL_SELECTION` marker as `NEEDED`; then publish TaskStore `RUNNING`. This observation authorizes
only that state projection. The new initial-selection round must perform its own fresh observation
before dispatch, and the consumed pre-wait `VERIFIED_QUOTA` context no longer excludes its account.
If the process crashes between writes, the Task remains waiting and reconciliation matches the
exact automatic owner-generation reservation or explicit resume request. It neither repeats a
completed observation nor starts work. If TaskStore acknowledges the transition but the caller
loses that acknowledgment, read the Task head and Run marker to confirm it. Clear any remaining v1
observer-retry entry only after the TaskStore transition is confirmed; cleanup is idempotent. Thus
each cross-store gap is recoverable and a missing marker never signals first use.

The existing v1 observer-retry file for `WAITING_FOR_QUOTA` remains readable and keeps its accepted
semantics. The Run round and Attempt binding change the ExecutionBundle contract. Additive decoding
of old bundles may be supported, but an old RUNNING Run without an authoritative round marker is
ambiguous and cannot automatically observe or dispatch. It requires supported explicit
reconciliation that verifies TaskStore, Run, Attempts and invocation receipts, then commits a
marker before any observer. Independent contract/storage review must decide whether the new fields
require an ExecutionStore format-version change. Do not assume old owner binaries can interpret
new bundles; require a clean owner stop and explicitly supported upgrade path before writing the
new format.

## Scheduling and locked visit

Keep the Task in `RUNNING`; do not add a new Task state. Add a bounded scheduler path for RUNNING
failover retries:

1. Discovery reads exactly one bounded TaskStore page for the configured Project, preserving its
   cursor and `(created_at_us, task_id)` ordering. It returns every current `RUNNING` and
   `RECOVERING` Task without consulting a timer or index. It does not call a provider, adapter,
   workspace, or mutate a record. A future schedule must never hide a RUNNING Task: it could have a
   newer open Attempt that requires recovery.
2. For each candidate, the owner invokes existing-fact recovery first. Only after recovery proves
   there is no unresolved Step/Attempt does a scheduled forward visit take the normal composite
   Task lock and process-use lease in existing lock order, re-read TaskStore and the current Run
   bundle, validate the Run marker, classify the exact trigger Attempt from its invocation
   receipt, validate the account binding, and obtain a fresh aware time. Any mismatch or
   uncertainty returns without observation or dispatch. Recovery and cancellation are not timer
   gated.
3. After locked revalidation and existing-fact recovery, if the matching `SCHEDULED` Run marker is
   future, return a bounded deferred outcome with Task state
   unchanged. If due, atomically replace it under the Task lock with `IN_PROGRESS`, a unique
   reservation ID and a conservative future fallback time before calling the observer. The current
   locked visit may perform exactly one bounded fresh-observation round for that reservation. A
   concurrent call sees `IN_PROGRESS` and defers. On failed/unresolved observation, replace the
   reservation with `SCHEDULED`, increment the failure count, and set the next time from the failure
   time and bounded back-off. If the process dies before that update, the `IN_PROGRESS` fallback
   still prevents immediate repetition. On success, retain the reservation until one Run CAS
   records `RESOLVED` and, when required, installs the successor `NEEDED` round with the next Run
   fact. Confirm TaskStore projection separately without clearing the Run marker. A fresh eligible
   selection may switch or retry according to the durable failure class and existing limits. Confirmed
   all-bucket exhaustion enters the existing `WAITING_FOR_QUOTA` path.
4. The Run marker does not bypass spending, provider identity, authorization, action, process
   containment, owner admission or invocation dispatch gates. Recheck live restrictions at the same
   boundaries as ordinary `run()`.

`run()` remains the explicit ProductRunner path; the owner calls a distinct scheduled visit so
automatic retry timing is not mistaken for caller authority. Existing explicit resume is a durable
Task-scoped request delivered before scheduler discovery by the recovery-first owner facade
(`PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md:120-158`). It must not be hidden behind an in-memory
cursor or discarded by a retry filter. Automatic due visits and explicit resumes from
`WAITING_FOR_QUOTA` use the `WAIT_RESUME` context and leave TaskStore waiting during observation.
An explicit request cannot bypass the accepted v1 QuotaWait retry due time or move the Task to
RUNNING after a failed/unresolved observation. A fresh eligible result is required before the
TaskStore transition. Resume does not bypass durable quota-failure
binding, provider account verification, current restrictions, recovery, cancellation, approval, or
spending gates. An unresolved request claim remains subject to the resume protocol's no-replay rules.

The owner already alternates RUNNABLE and QUOTA_WAIT lanes and reads one page per turn
(`product_scheduler.py:199-235,306-360`). Preserve that bound and cursor fairness. Deferred tasks
must not hold a Task lock or process-use lease while waiting. `RECOVERING` bypasses retry timers so
an open Attempt is resolved before any forward retry decision. Cancellation and STOP interrupt and
drain a started observation using existing owner visit/lifetime lease behavior; a deferred visit
returns promptly so retained cancellation requests and STOP can proceed.

## Exclusion and state transitions

For a current `RUNNING` Task whose latest settled Attempt is `VERIFIED_QUOTA`, the next automatic
failover selection excludes the exact failed account identity, not merely its profile ID. This
exclusion is reconstructed from the retained Attempt on every scheduled or explicit runner visit;
it does not depend on `_Next.fresh_failure`. On the immediate same-call selection, the just-returned
verified quota result is fresh and the failed bucket is skipped while distinct candidates are
observed. On a later due visit, the runner first re-observes the exact failed bucket under current
restrictions. A fresh EXHAUSTED result keeps it excluded while distinct candidates are checked. A
fresh AVAILABLE result clears the exclusion and may select it. An UNKNOWN/failed result schedules
back-off and keeps it excluded. If the bucket's identity cannot be proven, it is unresolved, not
distinct; do not dispatch a potentially shared-account profile or claim all accounts exhausted.

On due fresh observation:

- A distinct candidate freshly eligible under D8 may receive a SWITCH and normal Attempt. In one
  ExecutionBundle CAS, record the new Attempt's account binding and mark the prior selection round
  `RESOLVED`. If a crash leaves an open Attempt, recovery takes precedence; the tombstone cannot
  delay it.
- If the failed bucket is freshly confirmed EXHAUSTED and all distinct candidates are freshly
  confirmed exhausted, record the
  existing QuotaWait before TaskStore moves to `WAITING_FOR_QUOTA`. Retain the Run round as
  `RESOLVED` across the TaskStore write. Automatic due visits and explicit resumes use `WAIT_RESUME`
  while the Task remains waiting, then install `INITIAL_SELECTION` only after fresh eligibility.
  The `WAIT_RESUME` reading authorizes only the TaskStore transition; `INITIAL_SELECTION` requires
  a new fresh observation and does not inherit the consumed pre-wait quota exclusion.
- If an observer fails or returns UNKNOWN, keep `RUNNING`, retain quota exclusion, update back-off,
  and do not create/overwrite QuotaWait.
- For a `PROVIDER_RETRY` trigger, preserve the existing one-unverified-retry limits. A fresh
  AVAILABLE reading may permit that one retry; a failed read only schedules another fresh
  observation and does not become quota evidence.
- For initial selection before an Attempt, there is no quota exclusion. An observation failure
  schedules the same bounded retry but does not exclude any profile or bucket.

When TaskStore becomes `WAITING_FOR_APPROVAL`, terminal, or `WAITING_FOR_QUOTA`, retain the Run
round as a `RESOLVED` context tombstone while that Run remains active, except when an automatic
due reservation or an exact durable resume request installs a `WAIT_RESUME` round while the Task
is still waiting. A later Run
supersedes the marker only through the ExecutionBundle transition that establishes the new Run.
Re-read authoritative state before projection or cleanup of optional indexes. If index cleanup
fails, do not delete unrelated Project/Task data. A tombstone can never override the TaskStore head
or turn an approval/recovery/cancellation state into runnable work.

## Write ordering and crash boundaries

Note 2026-11-12: Run creation already writes the ExecutionStore genesis before the TaskStore
RUNNING publication (`ProductRunner.submit`, verified in the v2-lite document). The v2-lite crash
and lost-ack matrix refines the boundaries below for the same-file companion rows; the cross-store
rows of this table are unchanged.

TaskStore, ExecutionStore, invocation history and quota-wait records are separate durable stores.
There is no cross-store transaction. A write order alone cannot make them atomic. The safe design
must use an idempotent reservation tied to the exact Run/Attempt and reconcile all stores before
forward work.

| Boundary | Required interpretation and next action |
| --- | --- |
| Before an Attempt's initial account binding and launch verification | No provider dispatch is permitted. Retry pre-dispatch selection only after re-reading Task, Run, live profile and quota facts; child-side account verification is required before thread and turn start. |
| After the quota Attempt/receipt is durable, before failover reservation | The retained receipt proves quota class; the Attempt must already bind the account key. On restart derive the exact trigger from the current Task/Run. Before any repeatable observer call, write a reservation in the Run bundle. Never infer first use or an observer failure from a missing index. |
| After reservation, before observer launch | Reservation's future retry time prevents an immediate restart loop. At due time the owner revalidates the trigger and may issue a new observation ID. |
| During observer launch/response, or response lost | Treat the observation as unresolved, not exhausted. Keep the reservation/back-off and repeat only after due revalidation. A repeated read-only quota observation is not a model turn, but must remain bounded. |
| Observer failed, before retry schedule update | The prewritten reservation remains authoritative for timing. On restart do not treat the record as absent or immediately retry; at reservation due, re-read exact Task/Run/Attempt and continue. |
| Observer succeeds, before any runner transition | Keep the reservation until a durable transition or new Attempt proves what selection follows. If the process crashes, delay until due and observe again; never reuse the old reading as dispatch authority. |
| New Step/Attempt committed, before stale-index cleanup | Reconcile the open/current Attempt first. A round for an older Attempt cannot block recovery or another Attempt's lifecycle. Remove a stale index only after identity checks. |
| Confirmed exhaustion QuotaWait committed, before Task state update | Existing wait ordering remains authoritative: wait record first, then Task transition. Keep the Run `RESOLVED` tombstone. If Task remains RUNNING after a crash, complete the idempotent TaskStore projection without another observation. |
| Quota-wait automatic visit or explicit resume | Keep TaskStore `WAITING_FOR_QUOTA`. Bind Run `WAIT_RESUME` to prior Run/Attempt and QuotaWait identity; bind automatic mode to owner generation or explicit mode to the exact request. Respect the v1 retry due time; reserve in the Run CAS before observing. Failed/UNKNOWN updates observer-retry; EXHAUSTED updates QuotaWait and clears observer-retry. Both keep Task waiting. |
| Eligible quota-wait observation before RUNNING publication | In one Run CAS, mark `WAIT_RESUME` resolved and install successor `INITIAL_SELECTION` as `NEEDED`; only then publish TaskStore RUNNING. This result authorizes only that projection; initial selection takes a new fresh observation without the pre-wait quota exclusion. A crash between writes leaves a waiting Task that reconciliation matches without repeating observation or dispatch. Clear remaining v1 observer-retry only after RUNNING is confirmed. |
| Task state changes before optional-index cleanup | TaskStore wins for Task state; retain the Run tombstone. Future/nonmatching round data cannot dispatch. Index cleanup is retryable and Project/Task-scoped. |
| Missing/corrupt/foreign Run marker | Fail closed for automatic observer/dispatch. Do not reset back-off, infer first use or a distinct bucket, or write QuotaWait. Explicit recovery remains visible; an authorized explicit resume still requires supported marker reconciliation and fresh identity-verified observation under the same quota exclusion rules. |
| Owner crash/restart or lost acknowledgement | Start paging at `after=None`; reconcile Task, Run, Attempt, invocation and Run marker. Do not resume a stale in-memory `fresh_failure`, scheduler cursor, prior observation or dispatch authorization. |
| Concurrent scheduled, resume, cancellation or recovery calls | The per-Task lock serializes the authoritative revalidation and reservation. Exact retries are idempotent; different reservation/trigger data conflicts. A caller losing the lock rereads the current trigger and schedule. |
| Clock rollback/forward or missing clock | Require aware UTC. Compute monotone back-off from `max(now, prior next_retry_at)` and bounded count. A future schedule defers; due time permits observation only. A forward clock jump can make the schedule due early but cannot authorize dispatch without a new eligible observation. A missing/invalid clock fails closed. |

The initial-selection marker and its reservation are committed in the Run bundle before any
observer call. Each later reservation and back-off update uses the same Run CAS. The AccountBinding
is written atomically with the Attempt. TaskStore publication remains a separate transaction and
uses the explicit create-then-publish reconciliation above; do not claim cross-store atomicity.

## Cleanup and retention

Retain the Attempt account binding and Run round tombstone for the lifetime of the Run history.
Transition rounds to `RESOLVED` after a durable switch, confirmed transition to
`WAITING_FOR_QUOTA`, or when Task becomes approval/terminal/different Run state. A new `NEEDED`
round is installed only by the Run CAS for a later transition that requires observation. Cleanup
applies to optional indexes only and follows authoritative state writes; stale cleanup failure
cannot change Task state or authorize dispatch. Do not delete an account binding with the Run
round. Keep malformed
index files for diagnostics only if the existing storage security policy permits; never log account
hashes, provider output or exception content.

The Run round is a new ExecutionBundle format field. Existing v1 `WAITING_FOR_QUOTA` records retain
their current read/write behavior. The Attempt account binding is
an additive ExecutionBundle contract field; old bundles decode with no binding but are not eligible
for automatic cross-profile quota failover until identity is recovered safely. The implementation
slice must explicitly test wheel/source compatibility and whether the ExecutionStore format or
fixed resource digest requires a version change. Setup/open paths remain existing-only: no Runtime
open, owner start, or read path may create, migrate, repair, or initialize the retry root or a
database.

## Acceptance tests

Note 2026-11-12: case 10 and the storage-compatibility cases are specified by the v2-lite
slices a to e (explicit upgrade command, old/new binary refusal, installed-wheel matrix). Cases
about the round and binding persistence run against the v2 store.

Focused deterministic fake tests must prove:

1. Initial selection observation failure leaves Task RUNNING, no Attempt/Invocation/QuotaWait, a
   durable future retry reservation, no additional observer call before due, and a fresh observation
   only at exact due time. Repeat with a restarted ProductRunner and owner scheduler.
2. Verified QUOTA followed by another candidate's observer failure keeps one settled quota Attempt,
   no second Step/Attempt/invocation/result, and the same-account bucket excluded across repeated
   owner turns and restart despite a fake AVAILABLE response before due. At due, the failed bucket
   is freshly observed: a fresh AVAILABLE may select it; a fresh EXHAUSTED plus a distinct eligible
   bucket switches; only fresh all-exhausted readings enter WAITING_FOR_QUOTA.
3. Two profile IDs with the same recorded account identity are treated as one bucket. Missing,
   inconsistent or changed Catalog account identity never defaults to distinct; the failover visit
   blocks or requires a fresh identity-verifiable observation. A distinct bucket still switches.
   Provider identity missing or changed between owner selection, `thread/start`, and `turn/start`
   prevents the turn request from being sent, including across the child-process handoff.
4. Provider-class failure plus failed/unresolved quota observation remains provider failure, honors
   the one-unverified-retry and attempt limits, uses bounded back-off, and never converts unknown to
   QuotaWait. A fresh AVAILABLE reading permits at most the existing allowed retry.
5. Empty and full bounded TaskStore pages, cursor continuation, due boundary, restart cursor reset,
   fairness between Projects/lanes, and `RECOVERING` priority are preserved. A future record for one
   Task does not starve another Task, a due wait or another Project.
6. Cancellation and STOP during a deferred visit return promptly with no observer; during an active
   observer they drain under existing owner semantics before cancellation/STOP writes. Automatic
   due visits and queued explicit `WAITING_FOR_QUOTA` resumes remain waiting during observation.
   Failed/UNKNOWN results update v1 observer-retry; EXHAUSTED updates QuotaWait and clears
   observer-retry. Only fresh eligibility installs `INITIAL_SELECTION` before RUNNING publication.
   An explicit request survives STOP and all paths pass normal gates.
7. Crash injection across automatic and explicit `WAIT_RESUME` Run CAS, v1 retry-record/QuotaWait
   updates, TaskStore RUNNING publication, and lost acknowledgments verifies owner-generation or
   request identity, exact Run/Attempt matching, waiting state after failed or ambiguous
   observation, no repeated completed observation, no duplicate dispatch, and idempotent cleanup
   only after confirmed publication. Verify the successor initial selection performs a new fresh
   observation and does not inherit the pre-wait quota exclusion.
8. Crash injection at every other write boundary in the table verifies reservation replay, exact
   trigger matching, no blind Attempt replay, no duplicate dispatch, no stale record blocking new
   recovery, and no unsupported cross-store atomicity claim.
9. Missing, malformed, wrong-Project/Task/Run/Attempt, future, exactly-due, old v1 and unsupported
   Run markers plus aware/naive, backward and forward clocks follow the fail-closed semantics.
   Atomic write failure creates no dispatch; unknown-version data is never repaired in place.
10. Existing source/external installed-wheel compatibility verifies the old WAITING_FOR_QUOTA v1
   flow, cleanly stopped format upgrade, fixed resource digest behavior, and old bundle decoding
   with missing AccountBinding. Fake launch-boundary checks prove missing, changed, or mismatched
   account identity prevents `turn/start`; no live provider or model action is used.

## Implementation slices and open decisions

Note 2026-11-12: the open questions at the end of this section are answered by the proposed
v2-lite protocol, pending its independent review: the binding is a same-transaction companion
record, the format is bumped to 2 by an explicit single-transaction upgrade, and the failover
timer question remains open. Slices 2 and 3 below map to v2-lite slices a to c.

1. Independently review the AccountBinding schema and its source: which selector result is the exact
   observed account bucket, how Catalog settings revision is pinned, and how to handle a changed or
   absent identity. No automatic cross-profile dispatch is allowed without this decision.
2. Add the additive Attempt account-binding fact and focused selector/ExecutionStore compatibility
   evidence. This is a shared durable contract and needs independent review.
3. Add the versioned failover round to the per-Run ExecutionBundle CAS and its bounded
   crash/reconciliation tests. Preserve v1 wait records. Any file registry is an optional index
   validated against the Run bundle, never authority.
4. Add Task-locked scheduled RUNNING discovery/visits and recovery-first owner integration. Keep
   explicit resume queue priority, STOP/cancellation drain, scheduler fairness and per-generation
   dispatch gates in scope.
5. Run the installed-wheel fake-owner crash/observation/failover matrix, then independent M2-R1
   review. This proposal alone does not accept any implementation slice.

Open questions for independent review: whether the Attempt account binding belongs directly in
`AttemptRecord` or a same-transaction ExecutionStore companion record; exact backward-compatibility
and format versioning for old owner binaries; and whether failover timer expiration should share
current quota back-off settings or receive a separately pinned setting. Until resolved, no historic
account identity may be inferred from mutable Catalog state and no missing retry evidence may permit
automatic forward dispatch.
