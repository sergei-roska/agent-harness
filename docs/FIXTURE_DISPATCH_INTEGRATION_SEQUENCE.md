# Fixture dispatch integration sequence

Status: independently accepted e4c3 sequence decision on 2026-10-27, baseline
develop `66763d2`.
The [e4c2 control-only owner](FIXTURE_OWNER_PROCESS.md) is independently
accepted. This sequence introduces no dispatch implementation or authority.
The [e4c3b owned visit protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md) is
independently accepted on 2026-10-28 without implementation.

## Required boundary

The current owner refuses retained intent/report history and never calls a
Task runner. Its synchronous STOP confirms only control work. Removing that
gate or inserting a runner call would bypass execution reconciliation and
draining. The accepted [Runtime design](RUNTIME_CONTROL_DESIGN.md),
[resource protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md),
[binding context](FIXTURE_INTENT_BINDING_PROTOCOL.md) and
[runner cancellation drain](FIXTURE_TASK_RUNNER.md#cancellation-drain) remain
binding constraints.

Inspection of the current implementations identifies three separate needs:

- Safe access to existing per-Task business databases. Ordinary SQLite store
  constructors may initialize missing/empty files; OfflineRunDriver additionally
  opens graph state. Neither is an appropriate absence or closure probe.
- One owned asynchronous visit retaining the Runtime and preparation leases,
  exact original intent, fixed fake invocation checks and immutable observation.
- Integration into the actual installed owner, with bounded discovery, current
  control checks, STOP admission closure, complete drain and conservative restart.

## Ordered gates

| Slice | Outcome | Gate before implementation |
| --- | --- | --- |
| e4c3a | Fixed existing per-Task resource composition for audits | Exact [resource protocol](FIXTURE_TASK_RESOURCES_PROTOCOL.md), independent filesystem/composition decision review |
| e4c3b | One explicitly owned fixture visit with exact intent/report binding | Separate concrete API, live admission/invocation/action checks, retry/ambiguity and complete asynchronous lifetime protocol; accepted e4c3a implementation |
| e4c3c | Installed owner dispatch and STOP/drain integration, single generation | Separate [process/control/discovery protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md); accepted e4c3b implementation |
| e4c4 | Retained-history restart and abandoned-generation recovery | Separate closure-audited START, parked/unresolved original and crashed-owner protocol; accepted e4c3c implementation; required before e4d |

These are implementation gates within e4c3, plus e4c4, added on 2026-10-28
when the e4c3c decision kept the empty-journal START gate and moved restart
with retained history out of e4c3c. Only the e4c3a contract is concrete
enough for assignment after its decision review. The later descriptions below
are constraints for future protocols, not accepted signatures or permission to
implement them. e4d still owns whole-path Runtime acceptance; e5 transport and
M1-05f Task cancellation remain open. EMPTY_OWNER_ONLY behavior is unchanged.

## Admission, live checks and drain

STOP must close admission to new Task work and provider invocations, propagate
cooperative cancellation to an admitted visit and await its complete lifetime.
Already admitted work may persist genuine receipts, checkpoint repairs and
closure facts while draining. A STOP does not itself terminalize a Task.

The current runner has no Runtime guard before each graph write. Its retained
runner lock and F05 cancellation drain can compose with an outer retained
Runtime lease and preparation context. A fixed fixture adapter wrapper must
check live admission immediately before an actual adapter invocation; the
existing ActionAuthorizer alone does not gate that invocation. Exact simulated
actions also need live checks before effects. No new general per-node callback
is authorized by this sequence. Future implementation must prove this boundary
and state which already admitted persistence remains permitted during drain.

Control CAS is not a fence around independent Task/Run databases. Hold Runtime
ownership through all preparation, runner, callback, offloaded thread, saver,
report and cleanup work. Lock order is Runtime -> preparation lease -> runner
-> bridge. A cancelled or timed-out waiter cannot detach work or close a lower
context. Repeated cancellation cannot shorten that lifetime.

The runner cannot force-stop a noncooperative callback. A finite STOP wait or
cleanup budget does not authorize unlocking while work survives. The process
protocol must retain ownership and honest recovery facts until work actually
settles; it must not claim bounded hard termination or successful STOP merely
because a deadline passed. No new signal escalation or arbitrary PID cleanup
is approved here.

## Retained facts and restart

A cursor is not consumption. Discovery must revisit unresolved originals and
new submissions without minting a replacement intent, Run, Task or receipt.
An immutable intent, absent report or absent file does not prove an adapter was
or was not called. BUSY and transient report statuses are not settlement or
replay permission. CLOSED requires actual journal-verified closure and exact
spec/configuration/Run/invocation support through the accepted audit boundary.

The fixed Task resource handle adds safe composition only. It cannot establish
current Runtime ownership, resolve an ambiguous provider effect, certify a
report, or make five separate stores atomic. Future visit/restart protocols
must name exact reuse and refusal rules, observation IDs and retry limits,
partial-preparation handling, missing/corrupt history, and report-write failure
after a genuine runner return. Nonterminal prior-owner takeover remains
unsupported until separately reviewed evidence permits it.

## Decision evidence

This documentation-only batch requires independent decision review against
actual source APIs, structural ASCII/local-link/diff checks and proof that
source/tests/lock/toolchain remain unchanged. It claims no new application
test or dispatch behavior. Each implementation gate requires focused failure
checks, frozen full tests, locked tools/build, source-external installed-wheel
evidence, compatibility preservation and independent risk acceptance.

Independent decision review accepted this sequence and the exact e4c3a contract
only. Actual file identities, backend wiring, preparation lifetime, error
precedence, admission/drain limits and source/test/lock/toolchain equality were
checked. ASCII/local-link/diff checks passed. No new application test or
resource/dispatch implementation is claimed.
