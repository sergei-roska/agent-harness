# Fixture retained-history restart implementation

The [accepted e4c4 protocol](FIXTURE_HISTORY_RESTART_PROTOCOL.md) adds a
read-only closure gate before a fixture Runtime can claim another generation.
This implementation is fixture-only and remains subject to independent process,
recovery and authority acceptance. It does not establish e4d, product Runtime,
provider isolation, evaluator acceptance or live-provider behavior.

Slice R amendment: following the user decision recorded in
[MASTER_PLAN](MASTER_PLAN.md#m1-completion-target) and the
[M1 remaining design](M1_REMAINING_DESIGN.md#r---parking-unresolved-originals-at-restart),
the gate classifies every original as SETTLED, UNRESOLVED or CONFLICT (exact
definitions in the amended protocol). UNRESOLVED originals no longer refuse START;
CONFLICT still does. This document describes the amended behavior.

`runtime.fixture_restart` is imported only by `runtime.fixture_owner`. Its public
direct-module entry point requires the exact `fixture_test_only=True` opt-in and
an already held Runtime lease for the same state root. It inventories all
retained intents and observations with fixed, bounded watermarks, checks both
intent indexes and every observation-to-original link, and binds each original
through the accepted preparation context. It opens only existing per-Task
business stores.

For each original, the assessment compares initial Task and Run facts with the
prepared spec, then checks the current Task's immutable inputs and evaluation
plan. A terminal Task is SETTLED only with its closure, the exact terminal Run
revision and snapshot, and the exact RECEIVED invocation and closure fingerprint;
any disagreement is a CONFLICT. A Task that is PENDING or RUNNING whose present
facts all match the spec is UNRESOLVED: no Task database, or exactly one
zero-length store with no header and only safe companion files (a crash during
first store initialization). The zero-length store must be the first
non-initialized one in the fixed creation order (configuration, execution,
invocations, artifacts, tasks): every later store, including the Task database,
is absent and every earlier present store has been validated read-only against
its format and exact configuration pins and has no Run, invocation or artifact
facts (a gap, a later store present, a second zero-length file, non-empty
garbage or a zero-length configuration store is a CONFLICT); no Task yet; an
absent, PLANNED, DISPATCHED or unsettled invocation with nothing published; or a
settled receipt with a nonterminal Run or the exact receipt projection and only
spec-exact, byte-verified published results and report (a crash before Task
closure). A report may be published in the Run before its Task validation
reference is committed. It requires all result artifacts published and
declared, and its full contents must match a read-only fixture evaluation from
those verified bytes, including observed digests, byte counts and evaluated_at.
A Task validation reference requires the report to be published. The evaluator
uses the current result-only Task before that reference is committed, or the
exact preceding result-only Task revision after it is committed.
Observations that pass audit and report CANCELLED_BEFORE_DISPATCH,
WAITING_RECONCILIATION or BUSY are consistent with UNRESOLVED. BUSY is a
caller-only non-fact report: it is accepted only after the same independent store
checks and cannot mask a conflict or change classification. A fact-bearing
observation on an original with no Task store, or a closure claim without
closure, is a CONFLICT. The Task store validates the complete receipt chain,
including the pinned Run, invocation, artifacts and any byte-verified
evaluation report. Existing observations are independently audited against
that same bound context; a caller report alone never settles work. No
observation is required when direct Task/Run/invocation facts establish closure,
including a crash after Task closure and before observation registration.

After the first pass, the helper rebinds every original and repeats the current
Task/Run head checks while each context is live. It validates resource and
lease identities and requires unchanged intent and observation watermarks
before returning a frozen assessment value. The assessment contains selected
revision evidence for settled originals and the unresolved submission IDs as
data only; it is not reusable ownership or execution authority. If Task stores
cannot be opened, read-only checks validate every present predecessor store,
configuration pin and file identity, and prove that no Run, invocation or
artifact facts exist. No store is initialized or repaired. A published report
is recomputed read-only from the complete verified result bytes; this does not
run a provider or graph, mutate a Task, or write an observation. BUSY preparation
or storage reads propagate so the candidate leaves the exact pending START
available for retry.

Before a new generation claim, the owner requires the exact requested START to
remain pending, unbound, unexpired and targeted at the last allocated
generation. It observes the previous owner process and proceeds only when the
process is ABSENT or DIFFERENT_IDENTITY. It assesses retained history before
any recovery mutation. A conflicting history rejects that
unbound request (an unresolved original does not); BUSY or resource failures leave it pending. An absent
nonterminal owner is recorded FAILED with `RecoverAbandoned`, which records the
new candidate as observer and leaves old bound commands UNKNOWN. The new
`ClaimStart` guard repeats process, request and history checks. A crash between
recovery and claim leaves a terminal recovery fence and allocates no generation.

The claimed owner repeats assessment in the READY guard before acknowledging
RUNNING. Only after READY does it start the existing e4c3c lane. Older settled
and unresolved originals remain immutable and foreign to the new generation, so
the lane parks them and can process new submissions without revisiting old Tasks.
Unresolved originals (a crash before closure, a STOP before the DISPATCHED mark,
missing or never-initialized Task stores and uncertain invocations) stay visible
as unresolved and are never re-executed; they do not block restart. Conflicting
facts still block it. No prior-generation adapter call or Task/Run mutation is
authorized.

Deadline rule. The guards of RECOVER_ABANDONED, CLAIM_START and READY repeat the
full assessment, so their operation budget is the START command deadline, not the
fixed 2 s error budget or the 5 s command budget used for other control writes.
A guard that outlasts the deadline still fails closed (the START expires or the
candidate exits with START pending); a slow assessment alone no longer prevents
recovery of a dead owner.

Initialization limitation. A crash during a store's initialization COMMIT itself
(a non-empty file with a hot journal) is classified CONFLICT and blocks START until
an operator resolves it. Only the zero-length shape left before that COMMIT is
accepted as UNRESOLVED. This window is narrow and fails closed.

Latency limitation. Assessment cost grows linearly with the retained originals
(about one second each under load) and runs at the pre-recovery check, the
recovery guard, the claim guard and the READY guard, so about four times per START
that recovers a dead owner. Tens of retained Tasks therefore mean tens of seconds
per START, the synchronous controller result will routinely be PENDING, and a
caller START deadline below that cost expires. Callers must give START a deadline
proportional to the retained history and read the durable outcome. An incremental
recheck is future work.

Synchronous START result. `FixtureOwnerController.start` waits at most five seconds
for the registered command to settle, while the isolated candidate repeats the
history assessment at the pre-recovery check, the recovery or claim guard and the
READY guard (about one second each for two retained originals on a developer
machine, plus interpreter start). After a retained-history restart the immediate
result can therefore still be `PENDING` with `wait_status` `TIMED_OUT`; this is the
existing bounded-wait contract, not a refusal, and the command keeps its own
deadline. Callers and tests must read the durable command outcome afterwards
(`SUCCEEDED` with generation 2 on success). The accepted protocol allows no
shortcut that skips an assessment to shorten this wait.

Focused implementation tests cover empty inventory, exact opt-in and lease
binding, settled COMPLETED, FAILED and CANCELLED closures with next-generation
dispatch, missing, corrupt and wrong-spec Task stores, missing/zero Task
databases with retained Run/invocation facts and corrupt predecessor stores,
nonterminal Tasks and mutated
closure/plan pins, real crashes after intent and after the DISPATCHED mark, BUSY
inventory and preparation admission, dead STARTING-owner recovery, UNKNOWN and
live previous-owner processes, a held Runtime lease, stale START targets,
process-identity, process-observation and deadline changes at the recovery, claim
and READY boundaries, a crash after runner closure but before observation
registration, and a read-only check that assessment writes nothing through any
Task, Run, invocation, artifact, observation, control or adapter path. These tests
are implementation evidence; independent acceptance remains pending.

## Integration with durable cancellation (M1 core integration)

The restart gate classifies originals from retained execution facts only. A durable user
cancellation request ([F1](FIXTURE_CANCELLATION.md)) is a claim, not an execution fact, so the
gate neither reads nor writes `cancellations.sqlite`; the store is validated as part of the fixed
Runtime resource set before every assessment, and a request never changes a classification:

- A cancellation that reached the fake closes the Task CANCELLED with journal closure and is
  SETTLED like any other closure.
- A request with a crash before the DISPATCHED mark or in the adapter leaves the original
  UNRESOLVED (Task RUNNING, invocation PLANNED or DISPATCHED). It is parked, not re-invoked, and
  the request stays unchanged. The [fixture application API](FIXTURE_APPLICATION_API.md) reports
  the original and the cancellation as UNRESOLVED in the integrated candidate
  (`tests/unit/test_fixture_api_restart.py`).
- A cancellation request made for an already-parked original has no effect on its facts: the
  original stays UNRESOLVED and is never re-invoked.
- A STOP before the mark leaves CANCELLED_BEFORE_DISPATCH (Task RUNNING, invocation PLANNED),
  which is UNRESOLVED and parked even when a user request exists.
- A cancellation requested before an intent exists produces no original and never blocks restart.
- The scenario and fixed action policy (F2) apply to new work in generation 2 exactly as in
  generation 1.

Evidence: `tests/unit/test_fixture_core_integration.py` (real child owner crash after a
cancellation request in the pre-mark and in-adapter windows, STOP leaving CANCELLED_BEFORE_DISPATCH
with a user request, then START; UNSAFE_ACTION and PROVIDER_AUTH_ERROR new work in generation 2
over a parked original with a retained request).

The initialization-prefix check is also exposed read-only as `classify_uninitialized_task_stores`
(no lease or lock, no file written, behavior of the private check unchanged) so that the fixture
application API reads exactly the shapes this gate parks as UNRESOLVED and nothing weaker.
