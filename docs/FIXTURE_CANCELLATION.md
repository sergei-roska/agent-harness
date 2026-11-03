# Fixture Task cancellation (M1-05f, slice F1)

Status: implemented on `feat/fixture-cancellation` and integrated with restart parking on `feat/m1-core-integration`; the integrated candidate is pending acceptance.
Design source: [M1 remaining design, F1](M1_REMAINING_DESIGN.md#f1---task-cancellation-m1-05f)
and the amended paragraph in [Runtime control design](RUNTIME_CONTROL_DESIGN.md). This note
describes what the code does and does not do; it grants nothing beyond the fixture, fake-provider,
test-only boundary. There is no HTTP or operator command yet (slice T adds transport).

## Behavior

An operator durably requests cancellation of one submission. The request is a claim; the outcome
is always derived from retained execution facts and is never stored with the request.

1. Before an intent exists, the lane never mints, prepares or visits the submission. The lane
   attempt resolves its in-memory ledger entry as `RESOLVED` with detail
   `CANCELLED_BEFORE_INTENT`. Every later generation repeats the check, so a submission
   cancelled before its intent never gets one. A busy or unavailable read is `UNCOUNTED`
   (`CANCELLATION_UNAVAILABLE`) and nothing is minted; any other read error follows the lane's
   existing counted-attempt path and also mints nothing.
2. During an admitted visit, the lane latches a found request on the active job. The visit
   receives a per-visit user-cancellation event. The event is added only to the combined sources
   of the fixed adapter (`_FixedAdapter.execute`), never to the private graph event and never to
   the graph pre-mark checks. The fake therefore reports its own genuine CANCELLED receipt:
   pre-start (`started_at` absent) when the request is known at entry, or at the gate, policy
   wait or per-action point (`started_at` present) when it arrives mid-flight. The Run and Task
   close CANCELLED with journal closure, the observation is audited CLOSED and the lane entry is
   `RESOLVED`. A request known when the visit starts still marks DISPATCHED first; it is never
   `CANCELLED_BEFORE_DISPATCH`.
3. After the provider receipt the later graph nodes do not observe cancellation, so the Task
   still closes COMPLETED or FAILED. The request stays stored and is reported as finished first.
4. STOP and admission-close behavior is unchanged. A request is not an execution fact and does
   not block restart: a cancelled queued submission has no original, and a cancelled visited
   submission is closed and passes the restart gate.

## Components

| Piece | File |
| --- | --- |
| Request, receipt, registration, page models and port | `src/agent_harness/state/cancellations.py` |
| Standalone SQLite store `cancellations.sqlite` | `src/agent_harness/state/sqlite_cancellations.py` |
| Validated facade | `src/agent_harness/control_plane/fixture_cancellations.py` |
| Required fixed resource | `src/agent_harness/runtime/fixture_resources.py` (`resources.cancellations`) |
| Lane latch and polling | `src/agent_harness/runtime/fixture_dispatch_lane.py` |
| Adapter-boundary delivery | `src/agent_harness/runtime/fixture_visit.py` (`user_cancellation`) |

Store: format id `agent-harness-fixture-cancellations`, SQLite `application_id` 1096111183
(next unused; unique across every owned store, enforced by
`tests/unit/test_sqlite_format_identity.py`), `user_version` 1, pinned to one Runtime. Rows are
immutable and ordered by a sequence; at most one request per `submission_id` and per
`request_id`; capacity 1024; list pages are 1 to 64 with a watermark cursor. Registration for a
submission that already has a request returns the original stored request with `created=False`
(first request wins; a different actor, time or request ID is not an error, a different Runtime
or scope is a conflict). Corruption, a foreign or newer format and a changed header are refused
without mutation. A busy database is `StorageUnavailable` with the same short busy timeout as the
other fixture stores.

Facade `FixtureCancellationService(submissions, cancellations, runtime_id, fixture_test_only=True)`
takes explicit store handles, so it cannot provision anything. `request_cancellation(submission_id,
scope, actor_ref)` reads exactly one catalog entry, refuses an absent submission or a Runtime or
scope mismatch, derives `request_id` deterministically from the Runtime and submission, stamps the
current UTC time and registers. Nothing but the cancellation store is written.

Resources: `cancellations.sqlite` is a required file of the fixed existing resource set with the
same preflight, identity and companion-file rules as the other fixed files; it is part of the
resource fingerprint.

Lane: `_attempt` reads the store before minting (only for a job without an original). A
`_UserCancel` latch per job holds the request; the visit loop registers its event at start
(a latched request is applied immediately) and later requests are delivered with
`call_soon_threadsafe`, tolerating a closed loop. The lane polls immediately before the visit and
on owner-loop steps while the worker is alive, at most once per scan interval. Polling errors are
swallowed inside the poll (they are not cancellation, never reach the lane failure handler that
closes admission) and the next step retries.

## Limits

- Cancellation is cooperative and only for the in-process fake, which returns CANCELLED before any
  effect when the event is set at entry. An adapter that cannot do so is unsupported on this path.
- A request after the receipt cannot stop publication or closure.
- A never-dispatched attached original (a STOP before the mark, or a crash) stays truthfully
  unresolved; a user cancellation never closes it and reports it unresolved (derived by status
  reads, slice T). Outcome derivation is not implemented in this slice.
- The lane ledger is in memory; a request is durable, so each generation re-reads it.
- A request registered after the pre-mint check races only with intent registration and is then
  handled by the pre-visit poll.
  Status reads therefore claim a request with no intent as `NOT_DISPATCHED` only when no owner is
  active (see the fixture application API).
- No new Task state, no Harness-authored closure, no change to closure, audit, intent or
  observation formats.

## Evidence

- Store: `tests/unit/test_sqlite_cancellations.py` (create, replay, reopen, first wins, scope and
  Runtime conflict, strict arguments, pagination and watermark, 1024 capacity with exact-replay
  precedence, concurrent registration of one and of distinct submissions, BUSY, corruption of
  head, index, metadata and payload, foreign formats).
- Format identity: `tests/unit/test_sqlite_format_identity.py` (unique header across 11 stores,
  mutual refusal, Task formats refused).
- Facade: `tests/unit/test_fixture_cancellation_service.py` (opt-in, absent, scope and Runtime
  mismatch, exact replay, only the cancellation store written, read-only catalog use).
- Visit: `tests/unit/test_fixture_visit.py` (user event known at start marks then cancels
  pre-start, at the gate gives a started receipt, never reaches the pre-mark checks, after the
  receipt leaves COMPLETED, strict type).
- Runtime: `tests/unit/test_fixture_cancellation_runtime.py` (latch unit cases; request before
  intent never minted and others dispatch; unavailable store is uncounted; installed owner never
  dispatches a submission cancelled while stopped; gated visit gives a genuine CANCELLED closure
  and a settled restart assessment; polling errors do not close admission; request known at visit
  start; request after the receipt; STOP unchanged; installed-child cancelled-while-queued across
  generations; a gated child owner cancelled mid-visit followed by a successful next installed
  generation START).
- Regression: the accepted lane, visit, owner, resources, restart and format-identity suites run
  unchanged except provisioning helpers (the new required file) and the visit signature pin (the
  new optional `user_cancellation` parameter).
