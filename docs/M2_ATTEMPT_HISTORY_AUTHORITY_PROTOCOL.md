# Proposed bounded Attempt history authority protocol

Status: bounded authority direction independently reviewed on 2026-11-11. This protocol grants no retry,
provider, account, migration, or live-dispatch authority. The ExecutionStore v2 maintenance fence,
durable migration baseline, AccountBinding persistence, and RUNNING failover implementation remain
open.

## Problem and boundary

R1 needs to decide whether one exact Attempt is a settled quota failure, a settled provider failure,
or an unresolved effect before it schedules another observation or Attempt. Today the runner's
`failure_class()` does not require a settled receipt. With missing evidence it falls through to
`PROVIDER`; an unsettled receipt that contains quota evidence can also classify as `QUOTA`. The
SQLite ExecutionStore validates each later Run revision against its predecessor, but it accepts any
locally valid first receipt. Its `_load_scope()` also reads and validates every Run receipt for
current-head lookups and for exact-revision invocation validation. The current path therefore has
neither an authoritative initial Attempt sequence nor a bounded history lookup.

This protocol is limited to Product Runs. It does not prove raw database writes, process
containment, provider identity, live permission, or exactly-once effects. A coordinated rewrite of
SQLite payloads remains unauthenticated and unsupported.

## Attempt sequence authority

For a Product Run, the first ExecutionStore receipt is the Run genesis. It contains no Steps and no
Attempts. The existing ProductRunner creates an empty RUNNING Run before it appends a Step or an
Attempt. A legacy Product Run whose first receipt already contains a Step or Attempt cannot gain
automatic failover authority by inspection of its current head; migration must refuse it or route it
to explicit reconciliation.

Within each later revision, the Attempt tuple is the append-ordered sequence for the Run. Step order
is the Step tuple order. Attempt numbers start at one and are consecutive within each Step. An
Attempt belongs to its exact Step, and a new Attempt targets the final nonterminal Step. A successor
may append at most one Step and one Attempt, and it must retain every prior Step and Attempt in the
same order with immutable identity and lifecycle facts. A new Step cannot pass an unsettled prior
Step or Attempt. These rules extend the accepted storage guard in
[Execution Storage](EXECUTION_STORAGE.md); they do not make an unvalidated first receipt
authoritative.

The durable `QuotaObservationRound` is the selector for which Attempt may trigger a failover
decision. An automatic retry does not search older failures and guess which one is current. An
Attempt-bound round names the exact trigger Attempt and its AccountBinding. A new Run or successor
round supersedes older failure context only through its ExecutionBundle compare-and-swap. Open
Attempts are recovered before forward selection.

## Bounded current-head access

Note 2026-11-12: the bounded current-head read model below is not enabled by the proposed
[ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md). v2-lite keeps the existing full-history validation for failover decisions (two full Run
loads per classified visit) and does not claim bounded reads or an authenticated historical
baseline. The canonical genesis rule is enforced at write time for new v2 Runs; legacy Runs have no
genesis marker and block failover. The text below remains the direction for a later bounded-read slice.

After a v1-to-v2 migration has fully validated and certified a Run history, normal v2 decisions may
read the current `run_heads` entry and its one named `write_receipts` row. The receipt must decode,
match its SQL scope, revision and write ID, pass the local bundle and receipt validators, and name
the current head. That cumulative bundle contains the complete ordered Step and Attempt tuples.
Normal current-head access must not replay every older receipt.

A v2 write starts `BEGIN IMMEDIATE`, rechecks the v2 format under that transaction, reads the exact
prior head receipt, checks the expected revision, applies the existing successor-preservation rules
to that prior bundle, and appends the next receipt and head atomically. This keeps each write tied to
the current cumulative bundle without rescanning the full revision log. The current v2 migration
proposal can retain its three-table DDL; `run_heads` already identifies the one receipt needed for
this access pattern.

Exact-revision reads query the requested scope and revision directly and validate that row and its
decoded receipt. Exhaustive history validation remains available for migration and explicit
integrity inspection. Artifact lookup may still inspect the relevant Run history. These operations
must not be hidden inside each owner Attempt-classification lookup.

Invocation validation for one Attempt loads one current Run bundle and the exact invocation found
by `(project_id, task_id, run_id, attempt_id)`. If a decision needs multiple Attempt invocations,
the store boundary should batch those lookups against the same Run bundle. An owner visit must not
replay the complete Run receipt log once for every Attempt.

The bounded read model is enabled only after a durable maintenance operation has validated every
legacy revision, verified genesis and current-head identity, captured a recoverable migration
baseline, and completed the v2 format transition. A startup or owner visit may not treat a v1 head
as certified or silently switch read modes. The migration fence and crash recovery remain the gates
in [the v2 migration protocol](M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md).

This is a store-consistency boundary under supported store APIs, not cryptographic authenticity.
It does not detect an actor that coherently rewrites receipts, heads, format markers, and any
co-located summary. Such raw database edits remain outside the claim.

## Settled invocation authority

Before a FAILED Attempt can be classified for automatic failover, all of these facts must match:

- The Attempt belongs to the exact current Run and the exact trigger named by the current quota
  observation round.
- Exactly one invocation is retained for that Run and Attempt. Its key and plan match the Attempt's
  scope, Step, Agent, Provider, Profile, and pinned snapshot through the existing request-lineage
  validator.
- The invocation phase is `RECEIVED`, it has a retained receipt, and `receipt_is_settled()` is true.
  The receipt result outcome is `FAILED` and agrees with the Attempt outcome.
- The result `started_at` and `finished_at` exactly equal the Attempt's corresponding timestamps,
  matching the existing `derive_product_attempt_evidence()` contract.
- The persisted response actions and any action-journal entries satisfy the existing settlement
  validator. `UNKNOWN` effects, a missing result, an open action, or an unsettled process boundary
  leaves the Attempt unresolved.

Only a matching settled receipt may produce `QUOTA`, `NOT_STARTED`, or `PROVIDER` classification
under the existing failure rules. Missing, PLANNED, DISPATCHED, mismatched, or unsettled invocation
evidence produces `UNRESOLVED`; it never defaults to provider failure, fresh quota exhaustion, or a
retry count. The owner must fence forward observation and dispatch and use the existing recovery or
explicit-reconciliation path. Do not rewrite the Attempt to make the receipt fit.

`NOT_STARTED` remains the runner-authored settled result for a Task-turn request proven not to have
crossed the configured Task-turn dispatch handoff. In the owner-mediated Codex path this handoff is
the `turn/start` request; setup RPCs such as `thread/start` may precede it. A lost `thread/start`
acknowledgement may leave a provider-side session without a retained session ID. `NOT_STARTED` and
`effects=NONE` do not prove that no provider setup request, session, resource or billing effect
occurred; those facts require separate provider evidence and are not established by an offline fake.
This distinction does not grant authority to replay a provider Task turn. `QUOTA` requires the exact
settled quota evidence and exact AccountBinding named by the round. `PROVIDER` requires a settled
FAILED result that is neither NOT_STARTED nor verified quota. A successful Attempt, an older
Attempt, or a failure from another Run cannot authorize the current round.

An Attempt with an `AttemptReconciliation` uses the distinct `RECONCILED` evidence basis already
implemented by `derive_product_attempt_evidence()`. It must satisfy that path's exact invocation,
actor, configured process-boundary, and unknown-action confinement checks. Preserve the accepted
explicit reconciliation continuation through its existing route. Do not classify it as a settled
provider or quota failure, infer an AccountBinding, or let it create a `VERIFIED_QUOTA` round.
Participation in automatic cross-profile failover remains closed until a separate policy defines its
exact authority.

## Recovery, migration, and compatibility

The TaskStore current head identifies the current Run. The ExecutionStore current head identifies
the complete Attempt sequence. The invocation journal provides exact outcome and settlement facts.
The quota round binds those facts to the observation being scheduled. These stores have no
cross-store transaction; every caller re-reads all exact identities before a dependent transition.
Any missing or contradictory record fences forward work.

Before enabling the v2 bounded head path, migration validates every v1 receipt in revision order,
including a canonical empty Product genesis, contiguous storage revisions, head/write IDs,
snapshot identity, ordered Attempt prefixes, and legal transitions. It captures and verifies the
exact durable baseline and preserves all request/receipt payloads. The existing migration protocol
already blocks rollout until its maintenance authority and crash-recoverable baseline exist. This
proposal does not relax that gate or prescribe migration repair.

Old binaries must refuse the v2 store before opening Product resources. New binaries refuse
unmigrated or mixed formats. An old Product Run that lacks canonical genesis, an old Attempt without
AccountBinding, or an invocation whose settlement cannot be matched remains fenced until an
explicitly supported reconciliation supplies exact evidence. Mutable Catalog state is never used
to invent historical account identity.

## Required acceptance evidence

Note 2026-11-12: the migration crash and baseline cases below are replaced for R1 by the upgrade
crash and ownership cases of the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md); bounded-read cases apply only if a later
slice enables bounded reads. The invocation cases apply to the pure settled-invocation
classifier of v2-lite slice d.

- Pure validator cases cover canonical Product genesis, nonempty legacy genesis refusal, ordered
  Step/Attempt sequences, per-Step numbering, prefix removal/reorder, identity rewrite, legal
  lifecycle transitions, and terminal immutability.
- SQLite tests prove the v2 current-head read touches only the named head receipt, writes validate
  against the prior head under `BEGIN IMMEDIATE`, exact-revision reads validate the requested row,
  and exhaustive migration/audit still rejects any malformed earlier receipt.
- Invocation tests cover missing, PLANNED, DISPATCHED, RECEIVED, unsettled, mismatched-key,
  mismatched-plan, mismatched-outcome, unknown-effects, and settled quota/provider/not-started
  evidence. Unresolved cases do not increment retry counters or call the quota observer.
- Owner tests prove open Attempt recovery precedes failover, only the round's exact trigger is
  classified, no old Run or superseded Attempt is reused, and bounded reads do not multiply with
  the revision count or invocation count.
- Migration crash tests prove old/new binary refusal, maintenance persistence, baseline recovery,
  byte-preserving v1-to-v2 transition, and refusal of noncanonical Product genesis without writes.
- Independent storage and runtime review accepts the authority boundary before implementation
  enables RUNNING observation retry or cross-profile dispatch. All behavior remains fake-only; no
  live provider, account, model, credential, or paid action is part of acceptance.

## Implementation order and open gate

Note 2026-11-12: for R1, steps 2 to 4 below are re-sequenced by the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md)
(slices a to e): upgrade command and schema, attempt_bindings, run_failover genesis and round
compare-and-swap, settled classifier, then the scheduled RUNNING visit. The maintenance fence and
durable migration baseline named here are not required by that sequence.

1. Independently review this history and invocation authority contract against the accepted
   AccountBinding and observation-round protocols.
2. Extend the v2 migration protocol with the canonical Product genesis check and bounded current-
   head/exact-revision access rules. Implement and test the maintenance fence and recoverable
   baseline before changing Runtime read behavior.
3. Add settled-invocation classification and bounded lookup APIs, preserving the existing storage
   guard and fake-only failure behavior.
4. Implement AccountBinding and observation-round persistence, then the Task-locked scheduled
   RUNNING visit and installed fake-owner recovery/failover matrix.

Until these gates pass, R1 continues to use its current behavior only; this proposal does not make
that behavior safe for automatic failover and does not close R1 or M2.
