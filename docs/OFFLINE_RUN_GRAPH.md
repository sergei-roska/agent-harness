# Offline Run graph bridge

Status: independently accepted bounded M1-04c implementation, source commit `a008070`. Forty-three focused tests and 267 full-suite tests passed with locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel fake action/checkpoint/reopen/no-adapter replay check.

## Scope and authority

This slice connects the accepted Run bundle journal, complete provider invocation
journal and real LangGraph SQLite checkpoints for one explicitly opted-in offline
fixture invocation. It is not the product Runtime, Task lifecycle/evaluator,
Control Plane, accepted product Role, or live-provider path. A confirmed response
is never Task acceptance. Task/Run/Step/Attempt business states and action records
remain unchanged in this slice; only the Run checkpoint reference is projected.
The bridge accepts one stored Attempt in a Run; multi-Attempt sequencing is
unsupported and rejected before dispatch. The complete invocation journal is authoritative for dispatched/received provider
facts. The Run bundle pins configuration and referenced execution identities;
LangGraph stores workflow progress. Separate writes are not atomic together.

## Entry and ownership

The proposed provider-neutral `OfflineRunDriver` takes an explicit existing owned
state directory and requires `fixture_test_only=True`. It selects fixed separate
configuration, execution, invocation and graph database filenames inside that
directory, exposes the first three stores for explicit fixture preparation, and
discovers no native configuration, credentials, instructions or provider homes.
The existing launcher creates none of this state and gains no route or command.

`run(plan, adapter=None, authorizer=None, cancellation=None)` is asynchronous.
The adapter is optional and required only for a new planned dispatch; retained
response replay and checkpoint/projection repair work without an adapter. Before a new call, the
adapter must declare at least one supported test-only capability and support
every required capability using test-only TEST evidence. A supported non-test
capability or absent fixture evidence rejects dispatch. Receipt-only recovery
needs no adapter or renewed eligibility. This checks fixture
eligibility, not Python isolation or real-provider enforcement. Only the existing
opted-in fake adapter is validated. Core code depends on the provider protocol,
not a provider family, account or model. Caller callbacks are trusted fixture code.

A stable kernel file lock in the state directory is acquired nonblocking and held
for the whole operation, including cleanup. It serializes all compliant drivers
sharing that explicit state root, not just one coroutine or one Run. The inode is
never replaced/unlinked, and its descriptor is not inherited by subprocesses. A
second owner is rejected without graph or provider work. There is no lease,
background scheduler, process containment, or full M0-06 generation/command owner.
The in-process fake cannot leave a live provider child after a driver crash.

The graph database must have its own checked format identity/version. Foreign or
unsupported files are rejected before LangGraph setup. Partially initialized owned
files may finish setup; configuration/execution/invocation files must never be
adopted as graph state. The caller-owned state directory is trusted; hostile Python
code or external mutation outside the advisory ownership protocol is not isolated.

The implementation uses `configuration.sqlite`, `execution.sqlite`,
`invocations.sqlite`, `graph.sqlite` and the persistent
`.agent-harness-offline-run.lock` in the explicit state directory. Each database
keeps its own checked format. The lock inode is stable across driver instances.

## Stable identity and graph state

One graph thread/namespace is deterministically bound to the complete invocation
key. Graph input additionally pins a deterministic digest of the complete plan,
including native adapter/version/model/instructions and planned action arguments.
A reused thread with changed input is inconsistent before dispatch. A receipt
claim contains the full invocation key and retained receipt fingerprint. Neither
a digest nor a checkpoint authenticates an untrusted caller.

The current locked root StateGraph persists in namespace `""`, so the driver uses
that namespace explicitly and derives the thread ID from the full invocation key.
`Run.checkpoint_ref` encodes the actual saver ID as exactly `checkpoint.` followed
by that ID. Decoding returns the exact ID and saver lookups stay bound to the
derived thread and empty namespace. A saver ID that cannot fit the existing
`OpaqueId` contract fails closed; the driver does not rewrite, hash or fabricate
native checkpoint identities.

Graph state is small typed data: invocation identity, plan identity, and any
retained-response identity. It contains no mutable provider session, callback,
credential, raw log, whole snapshot, or artifact bytes. Use actual checkpoint
identities returned by the saver; never invent a checkpoint reference.

## Ordering and recovery

1. Acquire ownership and load the exact stored Run/Attempt/action bindings.
2. Register the immutable invocation plan and validate any existing checkpoint
   and pending node-output claims against current durable journal facts.
3. A planned node rechecks current fixture eligibility and cancellation, reloads
   the current Run bundle, requires its revision to match the graph's pinned
   revision, and revalidates Task/Run/Step/Attempt/action bindings. It then records
   DISPATCHED and calls the adapter once with explicit pinned inputs. The fake
   authorizer remains default-deny and checks every simulated action boundary.
4. Persist the full adapter response before the node returns its receipt identity.
5. Await synchronous graph durability, then validate the effective result, pending
   writes, latest completed checkpoint and retained journal receipt again.
6. Project only the actual checkpoint reference into the existing Run bundle with
   CAS and an idempotent stable write identity. Keep all other bundle data intact,
   including business timestamps; the storage receipt records this metadata write.

A DISPATCHED invocation without a response returns NEEDS_RECONCILIATION. There is
no supported durable effect lookup in the current fake adapter, so absence is
never treated as permission to call it again. Incomplete or UNKNOWN responses
remain retained and explicitly unresolved; no hidden retry or fabricated success.
A retained response can be replayed through a lagging graph without another
adapter invocation. Current permission revocation does not erase a receipt or
block receipt-only graph/projection repair; it blocks new applicable fake actions.

A completed response checkpoint is reused without creating another completed
checkpoint. A stored node output may survive as a pending write while the raw
checkpoint still holds only graph input; validate every pending receipt claim
against the invocation journal before `ainvoke(None)`, even if no node is pending.
After resume, validate the effective graph response and durable final checkpoint
again before projection. A missing, changed or unbound receipt blocks progress.

An already projected checkpoint is a no-op on retry. A stable write ID must never
be reused with a newly computed expected revision. Unrelated bundle fields must
not be overwritten, and stale/conflicting projection or checkpoint references
must be diagnosed rather than silently repaired. Invariant failure returns an
explicit INCONSISTENT observation or typed error without another provider call.

Cancellation is cooperative and bounded by the fake adapter's existing contract.
The driver owns and awaits its graph/checkpointer cleanup before releasing the
lock. Caller task cancellation propagates. If dispatch occurred without a retained
response, subsequent entry remains unresolved; cancellation does not authorize a
retry or claim that effects were absent.

The graph operation runs inside LangSmith's explicit disabled tracing context
with tracing parentage disabled. `langsmith==0.14.12` is a direct locked runtime
dependency so this boundary uses the verified API without modifying process
environment variables. This suppresses ambient LangChain/LangSmith tracing for
the owned operation; it is not a general network sandbox.

## Acceptance evidence

- Normal fake response, complete request binding, close/reopen, exact receipt and
  completed-checkpoint replay without another adapter call or Run revision.
- Actual child exit before/after journal registration, dispatch, response, final
  graph checkpoint and projection commits, plus before/after the adapter call.
  The fake has no durable effect commit. A disposable test-only wrapper ledger
  counts issued adapter calls and records observed fake results/effect counts
  across child processes. That ledger is measurement only: product recovery never
  reads it or treats it as reconciliation authority. Missing response stays
  unresolved, including after an observed fake effect; retained response repairs
  graph/projection without another issued call.
- Actual pending node-output commit survives before final checkpoint. Missing or
  conflicting response under that pending output blocks before resume/projection.
- Changed plan/key/native arguments, conflicting checkpoint or projection, revoked
  fixture permission, unknown/incomplete response, cancellation and foreign format.
- Two concurrent same-root drivers have one owner; cancellation/crash releases the
  lock only after owned cleanup or process exit. No real provider/model/network.
- Focused and full offline suites, lock/style/type/build/installed-wheel checks and
  independent recovery/concurrency review. No power-loss or exactly-once claim.

Graph integration with artifact bytes and fixture evaluation, Task acceptance and business lifecycle transitions,
HTTP/UI, full Runtime ownership and live providers remain later work. Full M1-04
stays open after this bridge. The accepted protocol research and durable boundaries
are documented in [Recovery Prototype](research/RECOVERY_PROTOTYPE.md),
[Execution Storage](EXECUTION_STORAGE.md), [Provider Invocations](PROVIDER_INVOCATIONS.md)
and [Local Runtime Lifecycle](LOCAL_RUNTIME_LIFECYCLE.md).
