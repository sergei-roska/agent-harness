# Fixture retained-history restart implementation

The [accepted e4c4 protocol](FIXTURE_HISTORY_RESTART_PROTOCOL.md) adds a
read-only closure gate before a fixture Runtime can claim another generation.
This implementation is fixture-only and remains subject to independent process,
recovery and authority acceptance. It does not establish e4d, product Runtime,
provider isolation, evaluator acceptance or live-provider behavior.

`runtime.fixture_restart` is imported only by `runtime.fixture_owner`. Its public
direct-module entry point requires the exact `fixture_test_only=True` opt-in and
an already held Runtime lease for the same state root. It inventories all
retained intents and observations with fixed, bounded watermarks, checks both
intent indexes and every observation-to-original link, and binds each original
through the accepted preparation context. It opens only existing per-Task
business stores.

For each original, the assessment compares initial Task and Run facts with the
prepared spec, then checks the current Task's immutable inputs and evaluation
plan, its terminal state and closure, the exact terminal Run revision and
snapshot, and the exact RECEIVED invocation and closure fingerprint. The Task
store validates the complete receipt chain, including the pinned Run,
invocation, artifacts and any byte-verified evaluation report. Existing
observations are independently audited against that same bound context; a
caller report alone never settles work. No observation is required when direct
Task/Run/invocation facts establish closure, including a crash after Task
closure and before observation registration.

After the first pass, the helper rebinds every original and repeats the current
Task/Run head checks while each context is live. It validates resource and
lease identities and requires unchanged intent and observation watermarks
before returning a frozen assessment value. The assessment contains selected
revision evidence only; it is not reusable ownership or execution authority.
It does not run a provider, graph, Task mutation, evaluator, or observation
write. BUSY preparation or storage reads propagate so the candidate leaves the
exact pending START available for retry.

Before a new generation claim, the owner requires the exact requested START to
remain pending, unbound, unexpired and targeted at the last allocated
generation. It observes the previous owner process and proceeds only when the
process is ABSENT or DIFFERENT_IDENTITY. It assesses retained history before
any recovery mutation. An unresolved or conflicting history rejects that
unbound request; BUSY or resource failures leave it pending. An absent
nonterminal owner is recorded FAILED with `RecoverAbandoned`, which records the
new candidate as observer and leaves old bound commands UNKNOWN. The new
`ClaimStart` guard repeats process, request and history checks. A crash between
recovery and claim leaves a terminal recovery fence and allocates no generation.

The claimed owner repeats assessment in the READY guard before acknowledging
RUNNING. Only after READY does it start the existing e4c3c lane. Older settled
originals remain immutable and foreign to the new generation, so the lane parks
them and can process new submissions without revisiting old Tasks. Unresolved
originals, missing Task stores and uncertain invocations continue to block
restart. No prior-generation adapter call or Task/Run mutation is authorized.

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
dispatch, missing, corrupt and wrong-spec Task stores, nonterminal Tasks and mutated
closure/plan pins, real crashes after intent and after the DISPATCHED mark, BUSY
inventory and preparation admission, dead STARTING-owner recovery, UNKNOWN and
live previous-owner processes, a held Runtime lease, stale START targets,
process-identity, process-observation and deadline changes at the recovery, claim
and READY boundaries, a crash after runner closure but before observation
registration, and a read-only check that assessment writes nothing through any
Task, Run, invocation, artifact, observation, control or adapter path. These tests
are implementation evidence; independent acceptance remains pending.
