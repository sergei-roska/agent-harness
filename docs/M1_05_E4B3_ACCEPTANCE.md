# M1-05e4b3 fixture journal integration acceptance

Status: independently accepted on 2026-10-26. Verdict: APPROVE. This documentation-only
batch starts from develop `bb059a0`. Production source, tests, dependency lock,
toolchain and storage formats are unchanged from the accepted audit source
`2231ff6` and its frozen verification.

The accepted [dispatch sequence](FIXTURE_DISPATCH_SEQUENCE.md) requires actual
catalog/preparation/control/intent/observation integration before e4c owner and
dispatch work. This gate covers that data integration only. It introduces no
Runtime process, queue consumer, submission command or execution authority.

## Criteria and evidence

| Criterion | Result | Evidence |
| --- | --- | --- |
| Actual original and preparation binding | PASS | The [binder](FIXTURE_INTENT_BINDING.md) reads both original intent indexes, actual retained submission/preparation facts, exact selected configuration/history and historical owner/START facts. It checks complete fixture scope, receipt, spec/history digests, Project revision, snapshot and relative root before retention. Tests and the installed-wheel flow use real accepted stores at selected revisions 1 and 2; matching invented claims do not replace those reads. |
| Original and observer histories stay distinct | PASS | The [historical control read](RUNTIME_CONTROL_HISTORY.md) preserves an exact global cutoff and selected-chain provenance. The binder retains the original owner facts; the [audit](FIXTURE_OBSERVATION_AUDIT.md) separately validates each report's observer and successful START. STOPPING/STOPPED and a newer observer generation do not rewrite the original intent or imply current ownership. |
| Exact scoped Task/Run and closure support | PASS | The audit reads exact initial and claimed Task/Run revisions, pins immutable Task inputs, snapshot and Run/Step/Attempt identity, and checks the complete retained invocation plan. CLOSED additionally requires the concrete Task journal's verified closure, its exact pinned Run and the matching RECEIVED invocation fingerprint. Missing/corrupt reports, wrong scope/revision/state/plan/fingerprint and valid standalone writes with fixture-pin drift refuse. A later claimed Run revision may exceed the closure pin. |
| Reports never become execution authority | PASS | BUSY remains caller-only with no execution-port reads. WAITING and pre-dispatch cancellation establish scoped inputs only, including DISPATCHED/no response, RECEIVED/unknown and later progression. Unreported intents prove neither a call nor its absence. Audit results do not settle an intent, accept product work, grant retries or dispatch, or infer historical signals from current phase. |
| Retention, recovery and handle lifetime compose | PASS | Standalone intent/observation journals preserve immutable originals and exact replay, bounded indexes/capacity and process-exit/concurrency behavior. Binder tests cover before/after intent-commit process exit, retained receipts, same-Task contention, held/released child leases, runner-lock handoff and cleanup failure propagation. Audit tests retain the live binding, revalidate it before every success and show repeated equal reads without extra execution or quiescent-state mutation. No cross-store atomicity is claimed. |
| Verification and compatibility | PASS | The frozen combined 1282-test suite includes the accepted historical read/binder/journal suites and 47 new audit cases. Locked tools/builds, a real installed-wheel bound/runner/report/closure audit at revisions 1/2, exact runtime pins and preservation checks passed. This batch changes documentation only and reuses that unchanged-source evidence. |

## Verification provenance

The independently accepted [audit delivery](MASTER_PLAN.md#68-m1-05e4b3c-fixture-observation-fact-audit-implementation)
records 47 focused and 1282 frozen full-suite tests (364.63 s), locked sync,
Ruff lint/format, both mypy modes (105 files), wheel/sdist and structural checks.
The independent reviewer reran the focused audit suite, strengthened pure-model
delta and installed-wheel smoke. All 47 applicable runtime pins matched the
lock; the external environment also contains development test helpers. Its
product package was imported from the installed wheel's site-packages, and the
installed audit bytes matched frozen source.

The smoke created real retained submission/preparation/control/intent facts,
ran the already accepted opted-in fake Task runner, retained its report, then
audited journal closure, caller-only BUSY and missing-report refusal. Executing
that explicit test fixture is not Runtime dispatch. Earlier real process-exit,
contention and corruption tests remain part of the unchanged full suite.

Preservation checks matched 203 package exports/85 schema exposures (including
Runtime), 117 prior direct-module schemas and all 49 pre-audit source files.
The new audit model is direct-module only; no prior model or durable format
changed. This documentation-only batch passed source/test/lock equality,
ASCII, local-link and diff checks plus independent integration acceptance. It
does not claim another application test run.

## Limits and next gate

Each store read has its own accepted snapshot and materialization bounds.
There is no cross-store transaction or historical caller-return timestamp.
The binder's child lease is not an outer Runtime owner lock; injected ports do
not prove physical root co-location, active ownership or hostile-Python
containment. The Task journal verifies retained closure evidence on read;
the audit does not reevaluate artifacts or establish product acceptance.

e4c still needs its own concrete fixture-owner/controller protocol, fixed
Harness-owned source/root wiring, global Runtime -> retained preparation lease
-> runner -> bridge ownership, live generation/mode/START/STOP checks at action
boundaries, conservative recovery, and draining every in-flight callback and
offloaded write before ownership release. EMPTY_OWNER_ONLY recovery cannot be
reused as dispatch recovery. e4d whole-path Runtime acceptance, e5 transport,
M1-05f cancellation, product UI, individual product Roles and live-provider
isolation/spending gates remain open.
