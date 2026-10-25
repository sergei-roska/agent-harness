# Validated fixture intent retention context

Status: independently accepted e4b3b decision on 2026-10-25. The accepted [historical control protocol](RUNTIME_CONTROL_HISTORY_PROTOCOL.md)
is a prerequisite. Its implementation must independently pass acceptance before
any binder implementation assignment; that acceptance is still pending at this
protocol decision. No binding implementation, fixture owner or dispatch is
accepted by this protocol-only decision.

The [implemented context](FIXTURE_INTENT_BINDING.md) subsequently passed
independent acceptance; the protocol-only decision below retains its scope.

## Outcome and limits

Compose configuration-only preparation with immutable intent retention after
checking original control/catalog/configuration claims against actual accepted
stores. Yield a context holding the existing preparation lease. No graph,
provider, Task/Run write, process, scheduling, observation report or new durable
format is introduced. Standalone stores still accept claim data; no durable
validation marker or execution permission is added to them.

Historical facts are retained claims, not proof that a process held an OS lock.
The original owner and original START remain unchanged through later generations.
Future e4c must hold outer global Runtime ownership and recheck live generation,
mode, START/STOP and restrictions at actual action boundaries, then drain all
work before releasing any lease. This context cannot substitute for those gates.

## Proposed API

Add control_plane/fixture_dispatch_binding.py, directly exported only. Compose
the unchanged [preparation context](FIXTURE_TASK_PREPARATION.md),
[intent retention](DISPATCH_INTENT_STORAGE.md) and historical control read:

```python
FixtureDispatchBinder(preparer, control, intents)
binder.bind(intent, *, fixture_test_only=False)  # synchronous context manager
```

preparer must be an existing FixtureTaskPreparer. control must be an explicitly
constructed SQLiteRuntimeControlStore configured FIXTURE_DISPATCH; supporting a
future alternative control adapter needs an explicit mode-bearing port contract.
intents is an existing FixtureDispatchIntentStore supplied by the caller. All
backends use explicit Harness-owned configuration; the binder discovers no
root, credential, CLI home, executable or environment value. Construction does
not open files or call a store. It creates no state directory or backend.

Context entry requires fixture_test_only to be the boolean True and complete
warning-free supported validation of FixtureDispatchIntent before any IO. Other
input classes, model_construct/model_copy malformed data, invalid fixture flag
or malformed fields raise fixed FixtureDispatchBindingInvalidInput. The binder
must revalidate on context entry, not rely on earlier context construction.

Yield BoundFixtureDispatchIntent with read-only original (the exact
StoredFixtureDispatchIntent), preparation (the live PreparedFixtureTask), and
control_observation (the exact RuntimeControlHistoryObservation). It is a
context-scoped handle, not a serializable validation token or authority record.
A validate() method refuses after exit, calls preparation.validate(), rereads
exact retained intent ID and compares complete original identity, and rechecks
historical owner/START facts. It does not resample source history or reprepare;
the existing retained child lease and accepted preparation binding are its local
resource boundary. Every actual execution caller still needs e4c live checks.
All handle properties and validate() refuse after exit. No new frozen result
schema, computed digest, timestamp or public projection is required.

## Entry order and facts

1. Validate strict inputs and explicit control.mode == FIXTURE_DISPATCH before
   any store call. A mode mismatch raises FixtureDispatchBindingConflict.
2. Read intents.get_intent(intent.intent_id) and
   intents.get_submission_intent(intent.submission_receipt.submission_id).
   Revalidate complete supported returned models without warnings. An existing
   ID must match the complete input intent. Both lookups must be absent or both
   must return the same complete original; a one-sided result is Conflict. A
   retained submission binding must name that same original. Mismatches are
   Conflict before preparation. No
   absent entry proves no runner call or grants a new Run.
3. Read control.get_history_at(intent.control_revision,
   owner_generation=intent.owner_identity.generation,
   command_id=intent.start_command_id). Revalidate the complete observation.
   Require exact Runtime/cutoff/selected IDs. Require an owner with the complete
   original identity and state RUNNING. Require a START command whose immutable
   command_id/runtime/target_generation + 1 match the original intent, outcome
   SUCCEEDED, runtime_state RUNNING, and acknowledged_by exactly that owner.
   Missing facts are Missing; inconsistent or incompatible facts are Conflict.
   Never use get_head, latest command, nearby cutoff or the current generation
   as a historical replacement. No wall-clock eligibility is inferred.
4. Enter preparer.prepare(intent.submission_receipt.submission_id). This existing
   operation validates actual retained catalog request/receipt, full fixture
   spec/scope/digest, bounded exact source history, target prefix/binding and
   configuration, and retains the child lease. The binder does not duplicate
   private preparation algorithms, open source/target stores or add filesystem
   formats. Existing preparation errors propagate unchanged.
5. Call preparation.validate(); completely revalidate its result and spec.
   Compare result.receipt to intent.submission_receipt, result.spec_sha256 to
   intent.spec_sha256, result.history_sha256 to intent.history_sha256,
   result.prepared_project_revision to intent.prepared_project_revision,
   result.snapshot_id to intent.snapshot_id, and result.relative_task_root to
   intent.relative_task_root. Require result.status CONFIGURATION_PREPARED,
   preparation.spec.digest equal to intent.spec_sha256, and the full spec
   Project/Task/Run scope equal to the retained submission receipt scope.
   A forged but internally consistent pure intent cannot bypass these checks.
   The supplied preparer owns its explicit root and Runtime; no result pathname
   or detached preparation-result object can substitute for its live context.
6. Call intents.register(validated_intent) only after every above check. Revalidate
   and compare its complete returned original intent/receipt with input and any
   existing original. Standalone store clock/capacity/replay/conflict rules remain
   unchanged. Recheck preparation.validate() and historical owner/START facts
   after retention, then yield the live handle. No newly recorded intent itself
   proves these checks will still pass later.

Do not impose new caller timestamp chronology or reject old retained originals
because a newer owner exists. Preparation retains its accepted full-spec time
eligibility; the original intent's requested_at remains claim data. Exact
originals through this context require fresh fact/preparation checks before
acknowledgment, including after a changed/missing source. Standalone original
inspection/replay remains available under its existing contract.

## Failure, cleanup and concurrency

Registration can fail after configuration preparation; preparation can finish
before an intent is retained; registration can commit before yield or caller
output is lost. Preserve all resulting facts and original IDs. Re-entry follows
accepted idempotency; do not clean databases, change IDs, create another Run or
infer dispatch absence. There is no cross-store transaction or exactly-once call.

Retain the child lease for the entire caller context. Release it on normal exit,
body exception, entry failure after acquisition or post-registration refusal.
Do not acquire the runner lock beyond existing preparation setup. No offloaded
work is started by the binder. Callers must drain their own work before exit.

Error hierarchy: FixtureDispatchBindingError, InvalidInput, Missing, Conflict.
New messages are fixed and sanitized; preserve causes. Existing StorageError,
FixturePreparationError and submission validation errors propagate unchanged.
Malformed data returned by supplied ports maps to BindingConflict with a fixed
message rather than exposing validation dumps/tokens. An already active body
exception must remain primary if lease release also fails, with cleanup failure
chained or noted without raw payloads. A release error on normal exit propagates.
Do not catch BaseException to report success or ignore failed lease cleanup.

Both concurrent same-Task callers must obey the accepted preparation lease;
retention also preserves its independent immutable scope uniqueness. Inputs and
ports are trusted in-process objects within the existing same-UID boundary;
hostile Python implementations/forged handles are not a sandbox. The binder
cannot establish physical root co-location of arbitrary injected ports and does
not claim that it does. e4c controls explicit fixed Runtime path binding.

## Required implementation evidence

Real catalog/facade/configuration/preparation/control/intent stores with selected
Project revisions 1 and 2; old owner history after STOP/new generation; exact
original replay and changed input/scope refusals; invented matching claims that
fail actual receipt/spec/history/mode/START/owner checks; malformed escaped
input/port responses without warning/normal-message leakage; strict gate before
IO; no runner/provider/Task/Run/graph calls; held/released child lease and runner
lock handoff; closed handle refusal; body exceptions/registration failure after
preparation; concurrent same-Task contention; process exit before/after intent
commit and recoverable re-entry preserving original receipts and exact source.

Run focused/full tests, locked tools/both mypy modes, wheel/sdist, source-external
exact-lock real preparation/binding/reopen smoke, old-schema/export/format
preservation, ASCII/local-link/diff and independent risk acceptance. Protocol-only
review needs structural checks, not application behavior claims.

Independent draft decision review approved the context lifetime, immutable
original binding, actual preparation/control fact checks, replay semantics and
authority limits. Its non-blocking clarifications are incorporated: both
original-intent lookups must agree and preparation comparisons are enumerated
exactly. No new application test or binding behavior is claimed.
