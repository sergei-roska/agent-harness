# M1-05 Runtime control implementation design

Status: independently accepted implementation sequence and M1-05a contract design on 2026-10-25. The accepted requirements are the [local lifecycle contract](LOCAL_RUNTIME_LIFECYCLE.md) and [specification](../Agent-Harness.md). M1-05a data contracts are subsequently implemented and independently accepted (`8e98b74`); see [Runtime Lifecycle Contracts](RUNTIME_CONTRACTS.md). The standalone [M1-05b command journal](RUNTIME_CONTROL_STORAGE.md) is also independently accepted (`40665d0`). The standalone [M1-05c2 empty-owner process](EMPTY_OWNER_PROCESS.md) and combined local EMPTY_OWNER_ONLY ownership gate are subsequently independently accepted. This design document itself adds no implementation or invocation.

## Baseline and outcome

Baseline `0496414` has an accepted offline Task path, independent configuration persistence, and a loopback FastAPI bootstrap. `run_fixture_task` owns a per-directory fixture graph lock; its Task and Run stores do not know a Runtime generation. `TaskStore` has exact-key reads and writes, but no task discovery or submission queue. The bootstrap has health/docs only. The fixture driver is therefore an integration component, not a Runtime owner or submission service.

M1-05 will keep configuration and inspection independent of a separately controlled Runtime. Begin with start/stop control of an empty owner process; task dispatch is unsupported until its own integration gates pass. This supplies independently verifiable ownership and command recovery before task execution depends on them. Existing launch behavior remains unchanged until an implementation slice documents a verified replacement or addition.

The development target remains one trusted local operator on Linux, one explicitly provisioned local state root and globally serialized action-bearing execution. No remote service, live provider, product Role or additional concurrency is introduced. The UI remains gated on M0-07 visual collaboration.

## Ordered slices

| ID | Independently checkable outcome | Required evidence and limits |
| --- | --- | --- |
| M1-05a (complete) | Pure versioned Runtime owner and START/STOP command data contracts | Strict validation, chronology, identity/acknowledgment binding, invalid data and JSON/schema tests. No storage, transitions, locks, clock reads, filesystem/process discovery or dispatch. |
| M1-05b (complete) | Standalone owned SQLite control journal | Review its concrete write protocol and database format before implementation. Atomic command identity/outcomes and owner generation transitions, CAS, original receipts, bounded reads, corruption/foreign-format refusal, concurrent writers and actual commit-crash tests. No process launch or lock claim. |
| M1-05c (complete, EMPTY_OWNER_ONLY) | Accepted [c1 local owner primitives](LOCAL_OWNER_PRIMITIVES.md) and [c2 empty-owner process](EMPTY_OWNER_PROCESS.md) | Real concurrent starts, descriptor inheritance checks, command/generation fencing, bounded stop and crash/reopen tests. The process does not accept Tasks, load providers or run an adapter. |
| M1-05d (partial) | Accepted [d1 independent local service](LOCAL_CONTROL_SERVICE.md); accepted [d2 local operator commands](LOCAL_OPERATOR.md), Task submission/dispatch remains open | Explicit state-root wiring, configuration save/read while Runtime is stopped, durable intents and honest command/status observations. Define concrete commands/routes and any HTTP write protection in this slice; current technical docs are not the product UI. |
| M1-05e | Bounded fixture submission/discovery and owned execution integration; [ordered e1-e5 sequence](FIXTURE_SUBMISSION_SEQUENCE.md) accepted, [e1 pure request model](SUBMISSION_CONTRACTS.md) accepted, e2 catalog protocol/implementation next | Review the queue, serialization limits, per-Task state-root mapping and dispatch fence first. Execute the accepted fixture path under one Runtime owner; correlate receipts with the generation and command. No live execution. |
| M1-05f | Attached-Task cancellation and integrated stop/restart recovery | Separately review the missing pre-dispatch closure/reconciliation contract; do not fabricate provider receipts. Verify cancellation races, old callbacks, queued/active Tasks, ambiguous effects and all cross-store crash windows. |
| M1-05 acceptance | Independently review configuration availability and separate Runtime lifecycle with the fixture path | M1-05a-f evidence, actual duplicate-start and stop/restart cases. M1 as a whole also needs the M1-06 UI and its submission/inspection/cancellation flow. |

These are delivery boundaries, not completed features. Each implementation item needs its own ownership, acceptance record and current checks. M1-05b-f may refine their private mechanisms without changing accepted product requirements; their unresolved contracts are explicit gates rather than implicit authority delegated to the fixture graph.

## Durable control authority

Use a control journal distinct from configuration, Task/Run, invocation, artifact and graph databases. One database is bound to one Runtime identity; changing that identity is not an adoption or migration. The journal's concrete format and transition requests are M1-05b decisions. A future integer format identity must be unique in the actual-header registry.

Control Plane records command intent and observes acknowledgments. Only a compliant owner, or an explicit lock-held recovery path, writes Runtime lifecycle transitions. Kernel ownership and durable records serve different purposes: a record or token never proves that its holder owns a lock, that a PID is alive, or that descendants have terminated.

START targets the last observed stopped/failed generation, with 0 meaning an explicitly initialized journal that has never had an owner. The journal compares that target and the command identity, then allocates exactly target + 1 with a fresh unpredictable token while the coordinator holds the stable owner lock. Allocate no generation on a stale target, changed duplicate command, expired request or occupied owner. Generation overflow fails closed.

STOP targets one positive generation. Acknowledgments and owner writes bind Runtime identity, generation and token, with a separate storage revision for CAS within a generation. A delayed command or callback cannot mutate a later generation. A different request cannot reuse an earlier successful command ID as a request to start again. Exact retries return original retained decisions; reading the current command is a separate operation from replaying a historical write receipt.

PENDING and UNKNOWN command outcomes remain unresolved facts. Reconciliation may append a new decision supported by current evidence; it never edits the original receipt. Expiry alone cannot mean SUCCEEDED, FAILED, STOPPED or absence of side effects. Deadlines bound permission to begin/continue the relevant operation; late observations may describe already established facts but do not revive an expired execution grant.

## Owner process and command ordering

1. Persist the immutable START intent before launching the bounded, known Harness owner process. The launcher does not import a provider, plugin or user CLI home. A crash before a durable owner claim may launch another empty candidate, but only one can acquire the stable lock and pass the command/head CAS. A late candidate for an older target cannot become a later owner.
2. The candidate takes the non-inherited nonblocking kernel owner lock. Before allocating a generation, inspect retained previous ownership, command and execution facts. No takeover follows from heartbeat expiry. Recovery of a previous generation is an explicit operation by the new lock holder, with its own process identity and evidence; it must not acknowledge commands as the dead owner.
3. Persist the generation/token, owner process identity and STARTING before dispatch-capable initialization. Enter RUNNING and acknowledge START only after preflight/recovery passes and the request is still eligible. In M1-05c, RUNNING means the empty control process is ready, not that task execution is supported.
4. STOP is first durably bound to the current generation and fences new dispatch. Persist STOPPING before cancellation/cleanup. Drain every in-process task and offloaded store write, reconcile any owned child/effect facts, then commit the terminal owner state and acknowledgment. Release the lock last. An error or deadline with unresolved facts records RECOVERY_REQUIRED and an unresolved command outcome rather than a clean stop.
5. A terminal record is durable history, not proof the lock is already free. There is a normal interval between committing STOPPED and releasing the lock. A new start that encounters the held lock reports contention; it does not create a generation or treat the previous record as permission to dispatch. A read-only status must distinguish recorded state from fresh ownership/process observations and their unknown/stale cases.

STOPPED and FAILED are eligible bases for START only after the coordinator verifies no unresolved owned work. A new lock holder that sees a prior nonterminal generation reconciles it before a new generation can dispatch. Owner death does not cancel an action or prove child termination. Live process containment remains separately gated by M0-04/M2; no host cgroup configuration is changed by these slices.

## Integration fences and outstanding task contracts

The existing fixture lock cannot substitute for the Runtime lock. Acquiring different per-Task roots must not permit multiple Runtime dispatchers. The global lock order is Runtime owner lock, fixture-runner lock, then offline Run bridge lock. Never wait for the Runtime lock while holding a lower-level task/graph lock.

The Runtime coordinator must hold its owner lock through the complete asynchronous operation and cleanup, validate the current durable identity before each new dispatch, and join outstanding callbacks/offloaded writes before relinquishing ownership. Generation checks in the new control journal alone cannot fence writes into existing independent Task/Run stores. M1-05e must prove the dispatch/write boundary and draining protocol; no HTTP handler directly calls the runner or writes a Task terminal state.

Submission must persist a bounded immutable request before queue discovery can dispatch it, pin configuration and fixture inputs, and derive an owned state root without treating arbitrary caller paths as authority. Its exact request schema, limits, per-Task mapping, queue/CAS and project-isolation contract are M1-05e gates. ConfigurationStore and TaskStore are separate authorities, so submission and creation require a retained idempotency receipt and recovery protocol rather than a claim of one transaction across them. Explicit discovery is needed; TaskStore exact-key reads are not a global queue.

`CANCELLED_BEFORE_DISPATCH` currently leaves an attached Task RUNNING, and post-Run Task closure requires a retained invocation receipt. M1-05f therefore needs a new, independently reviewed closure path for a never-dispatched attached Run, or a truthfully unresolved cancellation result. Do not call a fake provider just to manufacture closure evidence, turn UNKNOWN into CANCELLED, or claim that setting an asyncio event terminalizes a Task. Mid-flight cancellation must retain the actual receipt and process/effect evidence. A stop does not silently cancel all queued Tasks; queued work stays durable and undispatched until an eligible later owner or an explicit cancellation decision handles it.

RESTART is an acknowledged stop/reconciliation followed by a distinct explicit START. It is not a third command that bypasses the two boundaries. Task cancellation is not represented by START/STOP contracts; a later operation must pin exact Project/Task/Run identity and current generation, with its own accepted evidence.

## M1-05a data contract

All models use the existing frozen `ContractModel`, schema version 1, forbidden extras and supported Pydantic validation/JSON paths. They contain claims, not proof of ownership or authority. Revalidate objects at future external/state boundaries; trusted `model_copy`/`model_construct` escape hatches are not accepted input validation.

| Model or type | Fields and rules |
| --- | --- |
| `RuntimeGeneration` | Strict integer 0 through 2**63 - 1. Zero is only the command's never-owned target. Owner identities require a positive generation. |
| `RuntimeOwnerToken` | Strict 64 lowercase hexadecimal characters, generated unpredictably by the future coordinator. The model does not generate it. It is coordination identity, not a secret credential or authorization grant; future public status projections omit it. |
| `LocalProcessIdentity` | Explicit canonical lowercase UUID `boot_id`, strict positive signed-32-bit `pid`, and strict nonnegative signed-64-bit `start_time_ticks`. These Linux observations are caller-supplied data, not a signal/kill capability or process liveness check. No clock or /proc discovery happens in the model. |
| `RuntimeOwnerIdentity` | `runtime_id` using OpaqueId, positive bounded `generation`, `owner_token`. |
| `RuntimeOwnerRecord` | `identity`, `process`, state STARTING/RUNNING/STOPPING/RECOVERY_REQUIRED/STOPPED/FAILED, aware `created_at` and `updated_at`, optional `finished_at` and bounded `reason`. Creation <= update; STOPPED/FAILED require creation <= finish <= update; other states forbid finish. FAILED/RECOVERY_REQUIRED require a nonblank reason. The record retains historical process/token identity even when terminal. |
| `RuntimeCommand` | `command_id`, `runtime_id`, `actor_ref` as OpaqueId; operation START or STOP; bounded `target_generation`; aware `requested_at` and `deadline`. Deadline is later than request by at most 86400 s. STOP requires target > 0. START requires target < maximum, so the next generation is representable. A past deadline remains valid historical data; the model never reads wall time. |
| `RuntimeCommandRecord` | The exact `command`, outcome PENDING/SUCCEEDED/REJECTED/FAILED/UNKNOWN, optional `acknowledged_by`, `runtime_state`, `acknowledged_at`, and bounded nonblank `reason`. PENDING has none of those decision fields. Every other outcome requires acknowledgment time >= request and a reason for REJECTED/FAILED/UNKNOWN. Identity/state, when present, occur together and bind the command's Runtime; START acknowledgment identity is exactly target + 1, STOP acknowledgment identity is exactly target. SUCCEEDED requires those bound facts and RUNNING for START, STOPPED for STOP. FAILED/UNKNOWN cannot claim a successful state for their operation. REJECTED carries no owner acknowledgment/state because it did not execute the command. |

Reasons have a strict 1-1024 character bound and reject whitespace-only strings; caller sanitization remains required. No raw command lines, native homes, credentials, filesystem handles, child lists, arbitrary executable paths, Task records or provider configuration occur in these models. Native boot UUID syntax is separate from Harness OpaqueId syntax.

Acknowledgment time is an observation and may follow a deadline. This permits late records of an already established outcome, not delayed execution authorization. M1-05b must validate the operation transition against its live deadline and pinned durable state, and require evidence of that eligible transition when recording a later acknowledgment; pure cross-field checks cannot authenticate a claimed success or process identity. There is no model-level transition engine or suggestion that schema-valid RUNNING means a current owner exists.

M1-05a acceptance includes deterministic JSON round trips and schemas, nested immutability, strict booleans/numbers, bounds/overflow, UTC normalization and naive/numeric time rejection, UUID/token validation, terminal chronology/reasons, command deadline bounds and historical timestamps, start/stop generation rules, acknowledgment identity/state/outcome combinations, and no imports that discover state or invoke a process. Existing configuration/execution/provider/evaluation models and schemas remain unchanged.

## Verification and remaining gates

This design passed independent decision review and ASCII, relative-link and diff consistency checks. Existing 749-test evidence applies to unchanged code only; no new application test is claimed here.

Each implementation slice runs relevant focused failure checks and the repository's locked sync, Ruff lint/format, mypy, pytest and distribution checks, plus a source-external exact-lock wheel smoke where applicable. Journal and ownership changes need real concurrency/process-exit evidence. Process/permission claims require the actual enforcing boundary; fake tests do not prove arbitrary CLI containment. M1-05 and the M1 exit stay open until their own acceptance evidence exists.
