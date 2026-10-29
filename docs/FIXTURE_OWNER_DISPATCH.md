# Installed fixture owner dispatch

The accepted [e4c3c protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md) defines one
dispatch lane inside the installed [e4c2 owner](FIXTURE_OWNER_PROCESS.md): a
discovery scan, an in-memory retry ledger, one worker thread that runs the
accepted [e4c3b visit](FIXTURE_OWNED_VISIT.md), and a STOP/signal/failure drain.
This note records the implementation. It is the third and last gate of the
[e4c3 integration sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md); e4c4
(retained-history restart and abandoned-generation recovery) and the e4d
whole-path acceptance remain open. The implementation passed independent process/lifetime/authority acceptance on 2026-10-29, source `d784118`.

`runtime.fixture_dispatch_lane` is imported only by `runtime.fixture_owner`. It
adds no package-level export, database format, schema, dependency, operator
command or controller API, and changes no e4c3b, e4c3a, binder, preparer, runner
or store code. The installed child keeps its argv, environment, isolation,
resource fingerprint and lease handling; it always runs the fake scenario
SUCCESS with no gate.

## Behavior as implemented

- Single generation. The empty-journal START and READY gates are unchanged. The
  owner dispatches only originals it minted itself; after STOP any retained
  intent or observation refuses the next START (the START is rejected, never
  claimed).
- Lane lifetime. The lane is constructed right after READY commits and is
  stepped once per RUNNING loop iteration, before the bounded sleep. It owns a
  `FixtureDispatchAdmission` built from the owner's resources, the owner's
  lease, the owner identity and the owner's `control_lock`.
- `step()` never raises into the owner loop. In order: collect a finished
  worker into the ledger; return while a worker runs; return when the admission
  is closed; return within 1 second of the previous scan; otherwise scan and
  start at most one worker. An unexpected lane error (or a joined worker with no
  result) is recorded, closes admission and makes the owner loop raise, which
  takes the failure path.
- Discovery runs in the owner thread: up to 16 pages of 64 submissions in
  ascending sequence, skipping RESOLVED/PARKED ledger entries and entries whose
  retry is not due. A retained original owned by another owner is parked as
  foreign (applied to the ledger only when the scan ends normally). A
  `StorageUnavailable` read ends the scan with no selection, no ledger change
  and no admission close; every other discovery error is a lane failure.
- Worker, entirely in its own thread: pre-bind admission (`check()` plus the
  boundary-1 START history predicate); mint only when no original exists
  (admission re-checked before preparing; the preparation context is entered,
  result and spec revalidated, then exited); deterministic observation ID
  `obs-` plus 40 hex characters, advancing while a row exists (at most 64
  increases); admission re-checked before bind; bind; visit; sanitized outcome.
  Intent IDs are `intent-` plus 40 hex characters of SHA-256 over the specified
  ID JSON. A crash after registration is recovered by the next scan finding the
  retained original, never by minting another.
- Event loop. The worker creates its own loop and `ThreadPoolExecutor` default
  executor, runs the visit with `run_until_complete`, cancels any leftover task,
  shuts down async generators, calls `executor.shutdown(wait=True)` with no
  timeout and closes the loop, all before the thread returns. `asyncio.run` is
  not used.
- Ledger. CLOSED with JOURNAL_CLOSURE resolves; WAITING_RECONCILIATION,
  CANCELLED_BEFORE_DISPATCH and either store-full error park; a BUSY
  observation, any error after the attempt registered an intent or observation,
  and any visit conflict, binding or preparation error or ID exhaustion are
  counted retries due after 1 second; NOT_ADMITTED, `FixturePreparationBusy` and
  `StorageUnavailable` before any write by the attempt are uncounted retries.
  A submission parks on its fifth counted outcome. The ledger lives in memory.
- STOP. BEGIN_STOP as accepted; then `admission.close()`, then a no-deadline
  drain that joins the worker with `join(0.05)` polling; CONFIRM_STOP with the
  existing 5.0 second budget measured from drain completion. An expired STOP that
  never reached BEGIN_STOP leaves admission open. A signal during the drain makes
  the accepted confirm guard refuse and the owner takes REQUIRE_RECOVERY with the
  STOP unresolved.
- Signal and failure. `_require_recovery` first closes admission and drains the
  lane, so every REQUIRE_RECOVERY attempt follows the drain; `_run` drains again
  in its `finally` before the lease is closed, which covers every other return
  path. The lease is released last.
- `control_lock`. A `threading.Lock` created at candidate construction. The
  owner's control-store calls (head, command, list, receipt reads and `apply`)
  go through a small wrapper that holds the lock for each call only. The lock is
  also held around `resources.validate()` in the owner thread because that call
  reads the control head. The lock is never held across a sleep, a retry or the
  drain.
- Test seam. `_OwnerCandidate` accepts the keyword-only `lane_test_seam`
  (scenario and execution gate). `main()`, argv, `_internal_main` and the
  controller never pass it.

## Interpretations

- The protocol's "the lane step 1 head" is the head returned by the worker's
  first `admission.check()`; the minted intent records its revision.
- A boundary-1 `NotAdmitted` raised inside the visit after this attempt minted
  an intent is "an error after the attempt registered an intent" and is counted;
  a pre-bind refusal and a refusal on a revisit write nothing and are uncounted.
  Whether an attempt registered something is read back from the stores after the
  error; when that read fails the attempt is counted.
- CLOSED without JOURNAL_CLOSURE support cannot be built by the audit model; the
  lane would count it as a retry.
- The protocol names `StorageUnavailable` for busy discovery reads; foreign
  parking found earlier in the same scan is discarded with that scan.
- `lane.failure` records only the exception class name.

## Limits

A noncooperative worker holds the owner, its lease and the process
indefinitely: there is no deadline, signal escalation, detach or hard
termination. STOP latency includes the active visit's drain; the controller's
synchronous wait can return TIMED_OUT while the owner still drains and a later
inspect shows the committed result. Control-store writers in other processes
can still make a boundary 2 or 3 read BUSY; binder, bound-validation, visit and
audit reads are not under `control_lock`. A PARKED or unresolved original is not
settled and blocks any later START until e4c4. A crashed owner leaves a
nonterminal owner record and later START candidates exit without claiming. The
test-only fake provider is the only provider; no live provider behavior is
proved.

Focused check:
`uv run --locked pytest -q tests/unit/test_fixture_dispatch_lane.py tests/unit/test_fixture_owner.py tests/unit/test_fixture_visit.py`.

Acceptance: independently approved against all 14 protocol evidence criteria on 2026-10-29. Fresh reproduction passed 187 independent focused tests and 1656 frozen full-suite tests (736.39 seconds), locked sync/Ruff, standard and clean mypy (116 files), wheel/sdist and a source-external installed-child smoke with all 47 applicable exact runtime pins. No baseline flake occurred in that full run. Source and tests remained frozen.

Original implementation evidence on frozen source and tests (subsequently reproduced for acceptance above):

- 42 new focused tests (`tests/unit/test_fixture_dispatch_lane.py`, about 35
  seconds) plus the unchanged 39 owner and 106 visit tests: 187 passed in three
  consecutive runs (78.19, 81.46 and 86.22 seconds). The full suite passed 1656
  tests (599.30 seconds) on the same source; locked sync, Ruff lint/format and
  standard and clean mypy over 116 files passed, as did the wheel and sdist build.
- The accepted owner test module passes unchanged (39 tests).
- Real stores, real bound originals, the real runner and real processes: the
  installed child dispatches Project revision 1 and 2 submissions to audited
  CLOSED/JOURNAL_CLOSURE observations, STOP reaches STOPPED and the next START is
  rejected without a claim with retained facts unchanged. Two crash windows (kill
  after intent registration, kill after runner return before observation
  registration) use `SIGKILL` of a real owner process; the later START candidate
  exits without claiming and the retained intent and observation sets are
  unchanged.
- Lifetime claims use explicit events, not sleeps: STOP while the visit is
  blocked in the adapter gate and before the dispatch mark (CANCELLED receipt and
  CANCELLED_BEFORE_DISPATCH), a signal, an injected `_check_boundary` failure, a
  signal plus a second STOP during the STOP drain, an outside RECOVERY_REQUIRED
  head and a lane failure. Each asserts the admission is closed, the worker still
  alive while the owner has not yet written CONFIRM_STOP or REQUIRE_RECOVERY,
  no lane or executor thread alive at the recovery or confirm write and at lease
  close, and the lease released last. The controller's STOP wait returns
  TIMED_OUT while the owner drains and the late confirmation succeeds.
- Mutation probes (no drain in the STOP path, none in `_require_recovery`, none in
  the `_run` finally, an unlocked `apply`, `executor.shutdown(wait=False)`, no
  admission close in the drain, uncounted outcomes counted) each made the focused
  tests fail.
- A source-external installed-wheel smoke (fresh venv outside the source tree, 47
  of 47 applicable exact locked runtime pins matched; one emscripten-only pin is
  not applicable) ran the installed child through submissions at Project
  revisions 1 and 2, controller START, automatic dispatch to audited CLOSED, STOP
  to STOPPED and a refused START. The smoke uses copied development helpers and
  the locked test packages.
- All baseline source files except the scoped `fixture_owner.py` edits, 203
  package exports and 85 public schema exposures are unchanged. The lane module,
  its test file and this note are additive.
- Baseline note: `test_simultaneous_start_candidates_never_allocate_two_generations`
  is a pre-existing load flake. Under eight CPU burners the unmodified develop
  commit `58f9ba2` failed it in 5 of 40 isolated runs with transient
  `StorageCorruptionError` reads from the control store, and the new code failed
  it 1 of 15 times under the same load and once in 10 unloaded focused runs;
  none of these failures is in the owner or lane code.
