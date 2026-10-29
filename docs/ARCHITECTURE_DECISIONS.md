# Agent Harness - Architecture Decisions

Status: M0-01, both M0-02 contract slices and M0-03 provider exchange contracts passed acceptance. M0-05 has an accepted test-only recovery experiment and M0-06 has an accepted local lifecycle design. M1-01a/M1-02 standalone configuration persistence passed acceptance; M1-01b execution interfaces are accepted; the bounded M1-04a SQLite per-Run journal/history backend is independently accepted; M1-04b provider invocation persistence is independently accepted; M1-04c offline graph bridge is independently accepted; M1-04d standalone artifact content is independently accepted; M1-04e deterministic fixture evaluation is independently accepted; M1-04f bounded Task journal and M1-04g scoped history are independently accepted; M1-04h artifact and evaluation-report publication, M1-04i terminal Run projection and M1-04j journal-verified Task closure evidence, the M1-04k closure coordinator and the M1-04l fixture Task graph are independently accepted; the M1-04 offline milestone and F03 follow-ups are independently accepted; product acceptance and Runtime recovery remain open. The M1-05 implementation sequence and M1-05a pure Runtime lifecycle contracts are independently accepted. The local Control Plane bootstrap exists and M1-05 remains partial. This register does not assert that a product Runtime or provider integration exists. Accepted entries record source requirements and explicit user decisions. Proposed mechanisms require the stated experiments and review before acceptance. The [specification](../Agent-Harness.md) remains the product requirements source.

## 1. Accepted constraints

| ID | Decision | Consequence |
| --- | --- | --- |
| A01 | Python, LangGraph from the first version, FastAPI Control Plane, initial SQLite | Provider behavior and business policy remain outside LangGraph; M0-01 versions are recorded below, while future compatibility remains subject to evidence |
| A02 | One provider-neutral Harness for multiple independently configured projects | Project-specific roles/extensions/instructions do not require another orchestration core |
| A03 | Harness owns all Runtime configuration, instructions, roles, tools and state | No automatic inheritance from Codex/Claude homes, native repository instructions, hooks, MCP, skills, credentials, histories or billing fallback; unsupported isolation blocks the adapter |
| A04 | Registered Agent, Role, Provider and Account Profile are distinct | Agent count does not multiply account quota; delegation assigns registered capabilities |
| A05 | No unapproved spending; unknown billing fails closed | Explicit scoped paid opt-in is separate from ordinary profile selection or read-only refresh |
| A06 | Develop each product Role separately with the user | Example role names and development-session agent roles cannot become product defaults |
| A07 | Small cohesive batches; independent work can be parallel | One owner per checkout; shared interfaces and risk areas reviewed before dependent work expands |
| A08 | Topic branches/worktrees from develop, integration into develop, user-owned main promotion | Main preparation is complete; the full platform is not automatically the first release |
| A09 | Neumorphism, light/dark themes and convenient navigation are first-release requirements | Visual direction and representative states reviewed before substantial frontend implementation |
| A10 | Prior prototype is reference-only; no copying its code or architecture | Learn specific observations and verify them independently; do not import its native-home links or global switching model |
| A11 | M0-02a uses immutable, versioned Pydantic configuration contracts and embeds Harness-owned global instructions in each configuration snapshot | JSON ingestion validates exact selected definitions and extension pins |
| A12 | M0-02b uses versioned execution records, explicit lineage, immutable action fingerprints and scope-qualified artifact references | Local references and declared chronology are checked; actual authority, history, persistence and result truth remain separate runtime responsibilities |
| A13 | M0-03 uses immutable provider exchange contracts with pinned identities, explicit support/evidence and independent outcome, cause, process and effect facts | Missing support fails pure compatibility checks; provider claims, event delivery and result observation do not establish live authority, Task acceptance or replay safety |

### TOOLCHAIN - M0-01

Status: selected and verified as the development foundation on 2026-10-23. This pins the compatibility slice, not a final production deployment or provider contract.

| Component | Resolved version or constraint |
| --- | --- |
| Python | 3.13.12; project constraint `>=3.13,<3.14`; pinned by `.python-version` |
| uv | 0.11.3 tested; tool version is not repository-pinned |
| FastAPI | 0.161.1 |
| Pydantic | 2.14.1 |
| LangGraph | 1.2.16 |
| langgraph-checkpoint-sqlite | 3.1.2 |
| hatchling build backend | 1.27.0, exact build-system pin |
| Uvicorn | 0.54.0, local Control Plane bootstrap server |
| LangSmith | 0.14.12, direct pinned runtime dependency for scoped offline tracing suppression |
| Development tools | HTTPX 0.28.1, pytest 8.4.2, pytest-asyncio 1.4.0, Ruff 0.17.2, mypy 1.20.2, langchain-core 1.7.0 |

Rationale: Python 3.13.12 is the newest 3.13 patch offered by uv in the environment; the host has Python 3.14.4, which is outside the selected range. A narrow minor range prevents silent interpreter drift. `uv.lock` resolves the complete application and development dependency graph; build isolation uses the exact Hatchling pin in `pyproject.toml`.

Evidence: `uv sync --locked` passed. `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, and `uv run --locked mypy src tests` passed. `uv run --locked pytest -q` passed 2 dependency-compatibility tests: asynchronous LangGraph execution with a disk-backed SQLite checkpointer recovered after close/reopen, and in-process FastAPI/Pydantic validation for valid and invalid requests. LangSmith tracing was disabled and credentials removed from the test process environment. `uv build --wheel --sdist --out-dir dist` passed; the wheel imported from site-packages in an isolated Python 3.13 environment outside the checkout. These checks do not implement or validate TaskStore, product Runtime recovery, provider isolation, spending enforcement, UI, or a product Role.

Reproducible commands are documented in [README.md](../README.md). No model or provider request was made. The lock uses constraints, with exact transitive selections in `uv.lock`; future upgrades require rerunning these checks.

### CONFIGURATION CONTRACTS - M0-02a

Status: independently approved and integrated in merge `17f59b2`; the companion execution slice has also passed acceptance.

Decision: represent registered configuration and effective snapshots as frozen Pydantic v2 models, with schema version 1, forbidden extra fields, strict identifier/revision/limit fields, and immutable tuples. Reject bool/float/string coercion for schema versions and numeric/naive timestamps before Pydantic can coerce them. The effective snapshot embeds an explicitly supplied Harness-owned global instruction bundle with identity, revision, and text, along with exact selected definitions and extension pins. The bundle is not looked up from mutable ambient/global state on resume. Fixed machine policy remains live authority.

Rationale: typed, JSON-friendly contracts make configuration relationships checkable and keep the entire ordinary pre-task context reproducible without adding persistence or runtime policy. All input values and override text remain data; user instruction text preserves Unicode. This decision does not turn secret references, permissions, workspace references, or content hashes into verified authority.

Evidence: `uv run --locked pytest -q` passed 37 tests, including JSON/schema behavior, UTC normalization and range overflow rejection, strict invalid scalar rejection, exact Role/Agent/Profile/extension references, empty drafts, shared Profiles, list detachment, nested immutability, and Unicode. Ruff, strict mypy, format check, wheel/sdist build, and isolated wheel import passed. No provider, database, filesystem discovery, or authorization behavior was tested.

### EXECUTION RECORD CONTRACTS - M0-02b

Status: independently approved and accepted after targeted adversarial testing. Both M0-02 contract slices are complete.

The slice adds frozen, versioned Task/Run/Step/Attempt/Action/Approval/Artifact records and a one-run ExecutionBundle. Task artifact references include their producing RunScope; current-run references resolve locally, while prior-run references are checked only for Project/Task lineage and await future history lookup. Completed Tasks require declared acceptance criteria and validation artifact references. Unknown outcomes remain explicit; pre-start failures/cancellations do not require fabricated start/dispatch facts. Approved grants require explicit expiry and revocation records retain the earlier grant facts.

Action arguments are strict JSON-object strings. Schema-v1 normalization rejects duplicate keys, nonfinite floats, decimal-to-float precision loss, invalid surrogates, and nesting beyond 256 levels; it sorts keys, removes insignificant whitespace, and emits ASCII escapes. The intent fingerprint is computed from complete immutable action identity and is checked against ApprovalBindings. This is deterministic project encoding, not RFC 8785. No status transition engine, TaskStore, history lookup, authorization, provider adapter, artifact-byte verification, or external-action guarantee was added.

Evidence: the focused execution-contract suite passed 31 tests, the full suite passed 72, and independent acceptance confirmed lint, format, strict typing, build, lock integrity and isolated wheel import. A separate challenger passed 50 targeted probes of JSON/fingerprints, approval metadata, scope/reference integrity, artifact provenance, timestamps, mutable input and unknown outcomes. These checks do not implement or prove product Runtime, TaskStore, live authority or external-effect recovery.

### PROVIDER EXCHANGE CONTRACTS - M0-03

Status: independently accepted in source commit `ea4fcab`. No live provider execution was invoked or validated by this slice.

Decision: extend the immutable schema-v1 data boundary with pinned provider/adapter identity, explicit capability support claims, bounded execution requests, typed progress/terminal events, correlated results and distinct error categories. A pure lineage check connects requests to existing configuration and Attempt records; a separate compatibility check rejects missing, unsupported or unknown requirements. Result observation, confirmed execution timestamps, process termination and side-effect uncertainty are separate facts. Quota and billing claims retain separate provenance; reset hints and model-probe records provide no authority to run, retry or spend.

Rationale: the fake-provider lane needs a stable exchange format before an adapter, process supervisor, scheduler or persistence protocol exists. Local validation rejects contradictory data; provider claims and recorded evidence do not establish live enforcement, Task acceptance, artifact truth or safe replay. Runtime instruction assembly, adapter isolation, authentication, Spending Guard, recovery and result evaluation remain separate gates.

Evidence: 43 focused provider tests and 115 full-suite tests passed, with locked sync, Ruff lint/format, strict typing, wheel/sdist, isolated installed-wheel import and all 37 public model schemas. Independent review confirmed unknown timeout/cancellation causes without fabricated finish times, delayed terminal event observation, and result-only/progress-prefix streams. See the [delivery record](MASTER_PLAN.md#12-m0-03-delivery-record). Public fields and limitations are documented in [Contracts](CONTRACTS.md).

### RECOVERY RESEARCH - M0-05

Status: independently accepted test-only experiment, source commit `e4c142f`. Production recovery remains unimplemented.

The candidate protocol treats the business journal as authority for intent/dispatch/receipts, the graph as workflow progress, and a separate fake ledger as reconciliation evidence. The test graph executes or recovers one stable ActionIntent. Receipt reuse does not invoke the fake effect again; an ambiguous dispatch waits unless a supported lookup returns matching evidence. Current fake restrictions apply before resumed dispatch. Projection requires consistent pinned intent, full journal receipt and actual durable graph checkpoint identity.

Evidence: seven focused tests cover 12 abrupt before/after protocol commit points and a real committed pending-node-output crash, including valid cached-success resume and missing/conflicting journal receipts. All 122 tests, locked sync, Ruff lint/format, strict typing and wheel/sdist passed. Independent review reproduced the pending-write case and confirmed the repaired result blocks inconsistent projection without an extra invocation. The experiment uses separate local SQLite WAL stores (SQLite 3.50.4) on volatile `/tmp` storage; it proves the stated process-crash cases, not power-loss durability or production exactly-once effects. See [Recovery Prototype](research/RECOVERY_PROTOTYPE.md) and the [delivery record](MASTER_PLAN.md#13-m0-05-delivery-record).

### LOCAL RUNTIME LIFECYCLE DESIGN - M0-06

Status: independently accepted local-development design, source commit `9cc5335`. No Runtime, owner lock, command handler or process containment is implemented by this change.

The baseline is one trusted operator on local Linux, loopback Control Plane, an independent Runtime and globally serialized action-bearing execution. Durable immutable commands and owner-generation fencing combine with a stable kernel owner lock. Startup and restart reconcile orphaned execution before dispatch; bounded stop/cancellation preserve unknown effects and require verified descendant containment. Workspace identity is pinned and rechecked; developer worktrees do not provide product isolation.

Evidence: independent design acceptance and ASCII/local-link/diff consistency checks passed. Existing launcher and recovery evidence is reused only within its original limits; no new application test is claimed. Remote deployment, final release OS support, live-provider containment and lifecycle implementation remain gated. See [Local Runtime Lifecycle](LOCAL_RUNTIME_LIFECYCLE.md).

### CONFIGURATION PERSISTENCE - M1-01a/M1-02

Status: independently accepted, source commit `1af7b4f`. No TaskStore, Runtime or HTTP/UI integration is implemented.

Decision: a synchronous ConfigurationStore Protocol and SQLite adapter persist versioned ProjectDefinition and ConfigurationSnapshot JSON under project-scoped composite keys. Expected-revision writes and head updates share one transaction. Immutable exact retries do not move the head backward; rollback creates a new revision. Opening takes a write transaction before all schema/identity reads. Unknown/foreign formats and corrupt records/references are rejected; unsupported versions are not migrated or adopted. Explicit paths, bounded waits and portable errors keep storage separate from ambient configuration and execution authority.

Evidence: 15 focused tests and 137 full tests passed with lock/typing/style/build checks and an installed-wheel save/reopen outside source. Independent review verified concurrent first initialization, including a deterministic lock-order regression and repeated constructor races, alongside writer CAS, true pre/post-commit process exit, immutable snapshots and corrupted/foreign-format rejection. The API remains synchronous and standalone; asynchronous callers must offload it. See [Configuration Storage](STORAGE.md).

### EXECUTION STORAGE BOUNDARY - M1-01b

Status: independently accepted interface/validation slice, source commit `3aaf7d3`. This slice added no backend persistence or recovery; the separate M1-04a backend is recorded below.

Decision: per-Run bundle writes use strict versioned requests, stored records and exact receipts behind a synchronous ExecutionStore Protocol. CAS and original-receipt idempotency are explicit backend obligations. A per-Run TaskRecord is historical projection, not global current-Task authority. The artifact resolver requires exact Project/Task/Run/artifact identity and supports a prior Run of the same Task through an explicit history lookup.

Evidence: 11 focused tests, 148 full tests, lint/format, strict typing, locked sync, distributions and installed-wheel import/schema/lookup checks passed independent review. The helper establishes metadata availability and identity only; it never fetches a locator, validates bytes, grants permission or completes a Task. See [Execution Storage Boundary](EXECUTION_STORAGE.md).

### SQLITE EXECUTION PERSISTENCE - M1-04a

Status: complete after independent persistence-risk acceptance; source commit `e76f4db`. Full M1-04 remains open.

Decision: persist per-Run bundle revisions and original write receipts in a separate owned SQLite schema-v1 database. Scoped write IDs and expected storage revisions use one immediate transaction for receipt/head writes. Exact retries preserve the original receipt after newer revisions. Pinned snapshots are checked against configuration history; recorded action intents, dispatch/finish facts, terminal outcomes and artifact identities cannot be silently erased. Prior-Run artifact metadata resolves only by exact Project/Task/Run/artifact identity.

Evidence: 21 focused backend tests and 194 full-suite tests, locked sync, Ruff lint/format, strict mypy, wheel/sdist and a source-external installed-wheel save/reopen/replay/artifact lookup passed. Tests cover concurrent first opens/writers, CAS conflicts, corruption/reference rejection and abrupt child exit on both sides of the actual commit. This does not establish power-loss durability, graph recovery, global Task authority, live permission, artifact truth or exactly-once effects. See [Execution Storage](EXECUTION_STORAGE.md).

### PROVIDER INVOCATION JOURNAL - M1-04b

Status: complete after independent persistence-risk acceptance; source commit `935a24f`. Full M1-04 remains open.

Decision: retain one immutable complete provider request/action plan per scoped Attempt, monotonic registration/dispatch/response facts and the full normalized adapter response in a separate owned SQLite schema-v1 database. Exact response retries return the original receipt and digest; changed plans/responses conflict. Reads and replay recheck exact existing Run/Attempt/action lineage. The journal precedes execution-bearing graph integration so provider uncertainty, event prefixes, diagnostics and quota/billing evidence are not lost through a status-only projection.

Evidence: 24 focused tests and 218 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel register/dispatch/UNKNOWN-response/reopen/replay passed. Concurrent first opens and conflicting registrations/responses, reference/digest/key corruption and abrupt exits before/after registration, dispatch and response commits have evidence. This is response retention, without provider execution, graph reconciliation, Task acceptance, artifact-byte truth, live authorization or cross-database atomicity. See [Provider Invocations](PROVIDER_INVOCATIONS.md).

### OFFLINE RUN GRAPH BRIDGE - M1-04c

Status: independently accepted offline graph bridge; source commit `a008070`. Full M1-04 remains open.

Decision: an explicit fixture-only, one-Attempt bridge binds the complete invocation plan and retained receipt to a real LangGraph thread under the root namespace. A stable local kernel lock serializes compliant same-root drivers through async cleanup. Full response receipts precede checkpoint claims; pending node outputs and completed checkpoints are validated against the journal before checkpoint-only CAS projection. Dispatched calls without a response wait; complete receipt replay requires no adapter or renewed permission. Native saver IDs use the lossless Harness reference `checkpoint.<raw-id>`; all other bundle fields are preserved. Scoped LangSmith tracing suppression overrides ambient trace state without mutating process environment.

Evidence: 43 focused tests, 267 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and installed-wheel fake action/checkpoint/reopen/no-adapter replay passed. Actual commit crashes, pending node-output recovery, two-process ownership, cancellation during offloaded writes, URI-sensitive owned paths, foreign formats and poisoned tracing contexts have focused evidence. This is not Task evaluation/acceptance, artifact-byte truth, full Runtime ownership, provider containment or live execution. See [Offline Run Graph](OFFLINE_RUN_GRAPH.md).

### OFFLINE PROVIDER BOUNDARY - M1-03

Status: independently accepted offline fixture adapter, source commit `62b19ed`. Live provider execution remains unsupported/unverified.

Decision: the provider-neutral async interface returns typed exchange/action records. FakeProviderAdapter requires explicit test-only opt-in and fixed fixture identity/evidence. It validates request/action bindings and capabilities before work, uses a shared cooperative deadline/cancellation boundary, rechecks cancellation before effects and requests a fresh default-deny simulated policy decision for every action. Scenario selection is read-only. The fake invokes only internal counter state, never files, native tools, network, credentials or models.

Evidence: 25 focused tests, the combined 173-test suite, lint/format, strict typing, locked sync, distributions, installed-wheel offline fixture execution and independent review passed. These results cover typed fixture outcomes and cooperative in-process policy/cancellation only; they do not establish native containment, durable action authorization, spending controls, real effects or Task acceptance. See [Offline Fake Provider](FAKE_PROVIDER.md).

### STANDALONE ARTIFACT CONTENT - M1-04d

Status: complete after independent persistence-risk acceptance; source commit `ed2978c`. Full M1-04 remains open.

Decision: retain complete ArtifactRecord metadata and immutable bytes in one row under an exact Project/Task/Run/Artifact key in a separate owned SQLite schema-v1 database. A provider-neutral content port supports exact retries and history-backed verified reads. Size/type checks precede payload retrieval in one read snapshot; SHA-256 and complete metadata are checked before bytes are returned. Content defaults to a 1 MiB limit with a 16 MiB format ceiling; metadata is limited to 16 KiB. The owned `harness-artifact:sha256:<digest>` locator is an identifier and is never dereferenced.

Rationale: a single local SQLite transaction makes bytes and their metadata visible together without a separate filesystem rename/reconciliation format. The caller saves bytes before separately publishing metadata into execution history; cross-store atomicity and orphan cleanup remain explicit limitations. Hash equality establishes byte identity only, not task-specific acceptance or live authority.

Evidence: 22 focused tests and 289 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII/local-link checks and an isolated installed-wheel save/reopen/replay/prior-Run verified read passed. Independent acceptance reran the required checks and verified bounded reads, foreign-format refusal, concurrent initialization/writes, actual commit-boundary child exits and sanitized busy/FULL errors. No dependency or existing durable format changed. Task evaluation, provider/graph integration, automatic metadata publication, Runtime and HTTP/UI remain open. See [Artifact Content Storage](ARTIFACT_CONTENT.md).

F02 correction, source commit `a616e32`: the artifact application ID is `1096111176`, distinct from the graph's `1096111175`. Former pre-release artifact files are rejected without migration or repair; the schema remains v1 and other store identities are unchanged. Five actual-header/cross-format tests, 70 combined identity/artifact/graph tests and 294 full-suite tests passed with tooling/build/installed-wheel checks and independent acceptance. This corrects an identity collision missed by the initial review; distinct schema and format checks already rejected cross-opening.

### DETERMINISTIC FIXTURE EVALUATION - M1-04e

Status: independently accepted; source commit `207952e`. Task lifecycle/product acceptance and full M1-04 remain open.

Decision: a strict test-only plan pins canonical immutable Task inputs and exactly one digest/count expectation per criterion, covering all declared result artifacts. Core reads exact historical metadata once, checks a 16 MiB total actual-byte budget, pins those records, and independently verifies each distinct artifact's bytes once. It computes criterion and overall outcomes in a frozen versioned report with exact evaluator/plan identity. At most 64 checks are supported; input/plan digests use documented compact sorted JSON with ASCII escapes. A comparison mismatch is a failed report; missing or corrupt evidence is an error.

Evidence: 14 focused and 308 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions, diff/ASCII/local-link and a source-external installed-wheel success/mismatch/JSON/prior-Run check passed. Independent review verified strict literal aliases, coverage/pins, chronology, pre-read bounds, metadata pinning and missing/dishonest data. The implementation neither changes Task state nor publishes report artifacts, infers natural-language criteria, executes providers or accepts product work. See [Task Evaluation](TASK_EVALUATION.md).

### BOUNDED TASK LIFECYCLE JOURNAL - M1-04f

Status: independently accepted; source commit `281098b`. This is current Task authority for journal callers, without Runtime or post-Run terminalization.

Decision: a separate owned SQLite schema-v1 journal retains complete scoped Task requests/receipts and a CAS head. Task inputs, optional evaluation-plan digest and the one attached Run cannot change. It validates all scoped revisions, retained reference prefixes, timestamps and exact configuration/Run/artifact bindings before reads or replay. Historical per-Run Task copies may lag current authority. Pending creation and active/waiting/recovering transitions are supported; failure/cancellation is allowed only before Run attachment. All COMPLETED and post-Run terminal states remain unsupported until a separate Run/invocation closure protocol exists.

Evidence: 33 Task tests plus five actual-format tests (38 focused), 351 combined full-suite tests, locked sync, Ruff lint/format, strict typing, distributions, diff/ASCII/local-link and installed-wheel create/reopen/history/replay/terminal-rejection passed. Independent design review narrowed terminal authority and required full ancestor validation; separate implementation acceptance confirmed CAS/concurrency, actual initial/later commit crash boundaries, bounded payload/metadata reads, corruption refusal and six unique database headers. Every future owned database must be added to that actual-header registry. No existing format changed. See [Task Storage](TASK_STORAGE.md) and its [accepted design](TASK_STORAGE_DESIGN.md).

### SCOPED DURABLE HISTORY - M1-04g

Status: independently accepted; source commit `78cd6b0`. This is a read-only foundation, not Task closure or cross-store reconciliation.

Decision: add optional history ports alongside existing store protocols. Exact Run-revision lookup returns the original retained write receipt after complete existing chain/reference validation. Invocation lookup resolves the retained request ID from the exact Project/Task/Run/Attempt key and returns the full normalized record. Missing data never selects another scope or the current Run head. Existing protocols, schemas and provider behavior are unchanged.

Evidence: 10 focused and 318 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions, diff/ASCII/local-link checks and an installed-wheel exact Run/dispatched/UNKNOWN lookup passed. Independent review confirmed strict input/key/lineage validation, immutable receipt identity, preserved uncertainty and unchanged database bytes/rows across reads. These APIs expose facts for later closure checks and do not supply live authority or a current multi-store snapshot. See [Scoped Durable History](HISTORY_LOOKUPS.md).

### ARTIFACT AND REPORT PUBLICATION - M1-04h

Status: independently accepted; source commit `ba1f466`. This is evidence publication, not Task closure or acceptance.

Decision: a provider-neutral coordinator saves bytes, appends the exact ArtifactRecord to the Task's selected Run with CAS and declares the Task reference with a same-state CAS append, in that fixed order. Run and Task eligibility is checked before the first write and again on the exact heads that become each expected revision. A Run with Attempts must be settled (every Attempt RECEIVED and a projected checkpoint); a Run without Attempts must have no checkpoint reference. Write IDs are content-addressed; re-invocation with identical inputs completes or returns a verified no-op. Derived timestamps use max() over inputs and loaded state; input `created_at` is bounded by one injectable clock observation. A fixture evaluation report is recomputed against current verified evidence before publication and stored in a versioned, golden-pinned JSON byte format through the only VALIDATION path; a reference may not occupy both categories.

Constraint: the settled-execution check treats a non-null Run `checkpoint_ref` as proof of projection only because the offline bridge supports one Attempt per Run. Revisit this check whenever the bridge's Attempt model changes.

Evidence: 77 focused and 428 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel publication smoke with exact locked dependency versions passed. A decision review found a revision-fence gap and a zero-Attempt contradiction before implementation; both were resolved. Independent implementation acceptance confirmed re-checks on each CAS base, the real-bridge F1 window in both orderings, actual commit-boundary child exits for all three stores, two-process races and byte-identical bridge replay after publication. Cross-store atomicity, report authentication, post-Run terminal states and Runtime remain open. See [Artifact Publication](ARTIFACT_PUBLICATION.md) and its [design](ARTIFACT_PUBLICATION_DESIGN.md).

### TERMINAL RUN PROJECTION - M1-04i

Status: independently accepted; source commits `a07a547` and `bbbe916`. This is execution-record projection, not Task terminalization or acceptance.

Decision: a provider-neutral projector maps the complete retained invocation receipt of a settled one-Step, one-Attempt Run into terminal Attempt, Action, Step and Run records with one content-addressed CAS write, every rule evaluated on the exact base. Order: fixed-point ALREADY_PROJECTED check, invocation phase, then the remaining rules. Every Run artifact must already be declared by the Task journal head so projection cannot strand a half-finished publication. Projection requires a terminated process, known effects consistent with retained action records, and action times within the result window; incomplete, UNKNOWN, DISPATCHED or unaccounted outcomes return NEEDS_RECONCILIATION without a write. Planned actions absent from a settled response stay PLANNED; no cancellation is fabricated. Run COMPLETED means the execution finished with a successful provider result, not Task completion.

Explicit product-visible decision: a VERIFIED_QUOTA or other provider error maps to Run FAILED. This forecloses WAITING_FOR_QUOTA on that Run; quota waiting, new Attempts and multi-Run Tasks are later work and must not assume a failed Run resumes.

Evidence: 75 focused and 503 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel projection smoke with exact locked dependency versions passed. Round-1 decision review rejected a publication-stranding gap and unknown-effect terminalization; round 2 approved the fixes. Implementation acceptance found that action times were bounded only by result observation; a one-line fix bounds them by the result finish with regression and mutation evidence. Real publisher child exits, commit-boundary exits and two-process races have focused evidence. Task terminal states, UNKNOWN reconciliation and Runtime remain open. See [Terminal Run Projection](RUN_TERMINAL_PROJECTION.md) and its [design](RUN_TERMINAL_PROJECTION_DESIGN.md).

### JOURNAL-VERIFIED TASK CLOSURE EVIDENCE - M1-04j

Status: independently accepted; source commits `ea86c26`, `1210133` and `ee4a0df`. The closure coordinator is accepted separately as M1-04k.

Decision: the Task journal accepts COMPLETED, FAILED or CANCELLED after Run attachment, from RUNNING or RECOVERING only, with a schema-v1 closure record: the exact terminal Run storage revision and state, the Attempt, the retained invocation receipt fingerprint and, where the outcome table requires it, a bound evaluation report reference, digest, plan digest and outcome. The journal itself verifies, on write and on every current read, history read and replay: the pinned revision is terminal with one Step and one Attempt consistent with the receipt's result outcome, process termination, known effects and start/finish times; every Run artifact is declared; and the bound report is in the pinned bundle, byte-verified, decoded and consistent with the claimed outcome, plan pin, Task input digest and identities. The outcome table permits COMPLETED only for a COMPLETED Run with a PASSED report, FAILED for a failed Run or a FAILED report, and CANCELLED for a cancelled Run. Pure evaluation report contracts moved to `agent_harness.contracts.evaluation` without behavior change so the state layer can decode reports. Closure-free records serialize byte-identically; the SQLite format identity is unchanged, and an older build reports a closure receipt as corruption.

Trust boundary, superseding the M1-04f sentence for closure records: completion rests on a bound, decoded, verified report plus a receipt-consistent terminal Run. The journal does not recompute the comparison on reads; publication and the coordinator recompute. A trusted in-process caller that bypasses both and inserts fabricated report bytes directly is outside the boundary. Reading a closed Task requires the invocation and content stores.

Evidence: 108 focused and 611 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel smoke that wrote and reopened a COMPLETED closure built from real bridge, publication and projection facts. Round-1 decision review rejected unbound receipt/Run divergence, a caller-asserted outcome and an unreachable idempotent re-invocation; round 2 approved the revision. Independent implementation acceptance reran the refactor commit alone (503 passed), confirmed object identity and no import cycle, and found no blocking issues; three small follow-ups were applied. See [Task Closure Evidence](TASK_CLOSURE.md) and its [design](TASK_CLOSURE_DESIGN.md).

### TASK CLOSURE COORDINATOR - M1-04k

Status: independently accepted; source commit `af78ae5`. This is fixture-gated offline closure, not product acceptance or a Runtime driver.

Decision: `close_task` requires an explicit fixture opt-in before any store call. It first returns ALREADY_CLOSED for a terminal head whose stored closure equals evidence derived from current immutable facts, without calling the evaluator. Otherwise it requires a RUNNING or RECOVERING Task, a terminal Run that is the M1-04i projection fixed point (checked by a new pure helper), a RECEIVED invocation and declared artifacts. For a COMPLETED Run it selects the last validation report that decodes, lies in the Run bundle and pins the Task's plan and current inputs, recomputes it with the fixture evaluator and requires every field except `evaluated_at` to match; the outcome chooses COMPLETED or FAILED. Failed and cancelled Runs close without evaluation. Every rule is re-evaluated on the exact Task head used as the CAS base, with a content-addressed write ID; the M1-04j journal independently re-verifies the evidence. A COMPLETED Run without a plan pin or usable report stays open by design.

Evidence: 52 focused and 663 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel smoke closing a full fake path COMPLETED and then ALREADY_CLOSED. Independent acceptance also ran the focused suite from an installed wheel and confirmed exact-base re-checks, helper purity, selection and recomputation, the evaluator-free fixed point, real child-exit commit boundaries and two-process races. See [Task Closure Coordinator](TASK_CLOSURE_COORDINATOR.md) and the [design](TASK_CLOSURE_DESIGN.md).

### FIXTURE TASK GRAPH - M1-04l

Status: independently accepted; source commit `d880e19`. This is a fixture driver, not the product Runtime or an M0-06 owner.

Decision: following the specification's LangGraph orchestrator role, a fixture-gated outer LangGraph `StateGraph` sequences the accepted operations as nodes (configure, create, prepare, attach, execute through the bridge, publish results, evaluate and report, project, close) over authoritative stores. Graph state never authorizes a write or feeds a CAS base; every node re-derives eligibility through its accepted operation, and the final observation reads revisions from the stores. An immutable test-only spec holds every durable input and derives write and thread IDs. A runner-owned kernel lock (taken before a read-only preflight that refuses changed specs without writes, and before the bridge lock) makes it the single checkpoint writer. The outer graph uses scoped LangSmith suppression and synchronous durability; the bridge runs in a fresh context. Publication is gated on the M1-04i settled-outcome predicate. The task-graph checkpoint file is a new owned format (application ID `1096111178`) in the actual-header registry; the bridge's format helpers were parameterized without changing its identity.

Evidence: 67 runner and 10 format-identity tests, 735 full-suite tests, locked sync, Ruff lint/format, strict typing, distributions and a source-external installed-wheel smoke (COMPLETED, then an equal re-invocation with one adapter call). A 106-point crash matrix exits before and after every data-bearing commit across all seven databases; each point resumes and is compared by named fields and the directory's own receipt fingerprint; the dispatch-to-response window ends permanently in WAITING_RECONCILIATION without a second adapter call. The matrix found and fixed a resume defect at the outer input checkpoint. Two decision-review rounds and independent implementation acceptance passed. Planning, authorization and Agent selection nodes, UNKNOWN reconciliation and product Runtime remain open. See [Fixture Task Runner](FIXTURE_TASK_RUNNER.md) and its [design](FIXTURE_TASK_RUNNER_DESIGN.md).

### OFFLINE TASK PATH MILESTONE - M1-04

Status: independently accepted on 2026-10-25 at unchanged source baseline `53098a6`.

The accepted M1-04a-l slices establish the offline work item's create/validate/execute/persist/evaluate/finish path and TaskStore/checkpointer reconciliation. The complete fixture graph, failure and ambiguity behavior, scoped defensive boundaries and whole-path crash evidence passed all five acceptance criteria. This does not accept the M1 exit: product Runtime commands, task submission/cancellation through the Control Plane and UI remain M1-05/06 work. Product Roles, live enforcement and product acceptance remain open. Historical component sections above describe evidence available when each slice landed.

Evidence: independent inspection and locked sync, Ruff lint/format, mypy, 735 tests, distributions and a source-external installed-wheel import passed. The accepted unchanged M1-04l exact-lock full wheel flow is reused. Fixture-graph follow-ups N1-N5 were subsequently resolved in the separately reviewed F03 batch (`ede1416`). Its task-graph-only saver and format boundaries preserve original provider/node errors and map transient SQLite locks to unavailability, including when shared helpers wrap the original SQLite cause. Missing configuration revision prerequisites fail after conflict checks but before business writes; seeded later revisions still work. All four complete/failure/cancellation/evaluation-failure crash matrices passed in the 749-test suite, alongside required checks and a source-external installed-wheel flow with 47 exact locked runtime versions. No database identity or shared bridge behavior changed. See [M1-04 Acceptance](M1_04_ACCEPTANCE.md).

### RUNTIME CONTROL IMPLEMENTATION DESIGN - M1-05

Status: independently accepted on 2026-10-25; design only, no Runtime implementation.

The accepted M0-06 local lifecycle is delivered in ordered slices: pure owner/START/STOP data contracts, a separately reviewed durable control journal, an empty owner process and lock, independent configuration/control operations, fixture submission/dispatch, and attached-Task cancellation/recovery. Kernel ownership, generation/token CAS and command receipts remain separate from Task/Run and checkpoint authority. The existing fixture graph does not provide Runtime ownership or discovery. Drain-before-unlock and separate gates for queueing and never-dispatched attached-Task closure prevent those gaps from being hidden by an asyncio event or an owner row. The first data-contract slice is specified; concrete journal transitions/format, process coordination and write/API security need their own review.

Evidence: independent decision review and ASCII/local-link/diff checks passed. A nonblocking clarification binds deadline checks to the operation transition while permitting a later acknowledgment of an already established fact. Existing application checks are reused only for unchanged code; no application test or new supported command is attributed to the design. See [Runtime Control Implementation Design](RUNTIME_CONTROL_DESIGN.md).

### PURE RUNTIME LIFECYCLE CONTRACTS - M1-05a

Status: independently accepted; source commit `8e98b74`. These are data schemas, not a Runtime process or command journal.

Decision: add bounded immutable process/owner identity, owner record and START/STOP command/acknowledgment models. They enforce strict generation/token/native identity inputs, ordered aware timestamps, terminal state/reason rules and exact operation/generation/state acknowledgment binding. PENDING/UNKNOWN stay distinguishable; historical deadlines and late observations remain representable without reading a clock or reviving authority. Existing configuration, execution and provider schemas remain unchanged.

Evidence: five focused and 754 full-suite tests, locked sync, Ruff lint/format, mypy, wheel/sdist, ASCII/link/diff checks and independent shared-contract review passed. The source-external installed-wheel smoke preserved all 36 prior public model schemas and verified all 47 applicable exact locked runtime versions. Lead review found that some initial negative tests failed for missing acknowledgment fields before reaching their intended rule; otherwise-valid base records and targeted mutations corrected that evidence before final verification. Journal transitions/format, lock/process ownership, dispatch, queueing and cancellation remain gated in M1-05b-f. See [Runtime Lifecycle Contracts](RUNTIME_CONTRACTS.md).

### STANDALONE RUNTIME CONTROL JOURNAL - M1-05b

Status: independently accepted, source commit `40665d0`; standalone EMPTY_OWNER_ONLY storage only.

The separately accepted [journal protocol](RUNTIME_CONTROL_JOURNAL_DESIGN.md) defines one owned EMPTY_OWNER_ONLY control database with global CAS, immutable original write receipts, bounded per-command and per-generation history, semantic lifecycle transitions, explicit deadlines and separate abandoned recovery. The journal stores coordination observations; OS locks, process liveness and cleanup remain M1-05c responsibilities. Existing Task/Run/invocation/artifact/checkpoint formats and launch behavior are unchanged.

Evidence: 62 focused and 806 full-suite tests, locked sync, Ruff lint/format, mypy, wheel/sdist and source-external exact-lock wheel lifecycle/reopen/replay smoke passed. All 42 existing public schemas and 47 applicable locked runtime versions matched. Independent review and a targeted receipt-chain challenger confirmed semantic history and original-receipt checks, composite cursor pagination, constructor contention classification and observer-only abandoned recovery. See [Runtime Control Storage](RUNTIME_CONTROL_STORAGE.md). No owner process, dispatch or Task integration is claimed.

### LOCAL OWNER PRIMITIVES - M1-05c1

Status: independently accepted, source `2a910b0`. No Runtime process or journal mutation is implemented.

Decision: derive exactly runtime-owner.lock from an explicit canonical owned local root; retain a stable non-inherited kernel-lock lease with inode checks. Bounded Linux boot/PID/start-tick observations distinguish exact match, different identity, absence and uncertainty without granting signaling or takeover authority. The separate c2 protocol and local EMPTY_OWNER_ONLY process implementation are subsequently independently accepted.

Evidence: 29 focused and 835 full-suite tests, locked sync, Ruff lint/format, standard and clean mypy, wheel/sdist and exact-lock installed-wheel primitive checks passed. Real process races, abrupt holder exit, exec non-inheritance, /proc and zombie observations are distinguished from injected UID/read failures. Independent review corrected unsanitized descriptor syscall errors; combined unknown boot/missing PID stays UNKNOWN. All 42 old public schemas and 47 applicable locked runtime versions matched. The existing journal has only a narrow TypeAdapter typing interop correction. See [Local Owner Primitives](LOCAL_OWNER_PRIMITIVES.md).

### EMPTY OWNER PROCESS - M1-05c2

Status: independently accepted, including the combined c1/c2 local EMPTY_OWNER_ONLY ownership/process gate. M1-05d-f and Task execution remain open.

Decision: an explicit local controller persists command intent before a fixed installed isolated Python launch. The child holds the stable c1 lease before generation allocation and revalidates lease, generation/token, process observations and command eligibility at retry boundaries. Readiness and STOP acknowledgments are durable journal facts; process/lock observations are separate non-atomic samples. Registration, launch/wait, final read-only observation and error exit have distinct finite budgets. Only definite old-process absence or different identity permits independent empty-only abandoned recovery; unknown or matching processes, including zombies, block takeover.

Evidence: 38 final focused process tests, Ruff lint/format, both mypy modes, distributions and source-external installed-wheel process checks passed. The earlier full run passed 872 tests before a narrow constructor error wrapper; independent review accepted targeted final-delta verification rather than claiming a full final-source run. Real concurrent starts, parent exit independence, early/tail STOP, before/after claim/readiness/STOP/recovery crashes, retained receipts, actual SQLite contention and signal/error paths are covered. Independent checks matched 66 prior public schema exports, 138 prior export names and 58 installed locked package versions. No durable format, Task/Run behavior, bootstrap route, provider, product Role or UI changed. See [Empty Owner Process](EMPTY_OWNER_PROCESS.md).

### INDEPENDENT LOCAL CONTROL SERVICE - M1-05d1

Status: independently accepted, source `33ed1e4`; M1-05d2 operator commands are subsequently accepted.

Decision: expose five configuration and three empty-owner operations through one synchronous facade, with independently lazy cached backends. Validate strict inputs before provisioning, pin/revalidate the canonical root, and exclusively provision the fixed configuration file with mode 0600. Refuse unsafe existing paths/modes without repair. Preserve accepted storage/control results and errors without a new persistence format or cross-store transaction.

Evidence: 18 focused and 891 final-source full-suite tests (296.81 s), locked sync, Ruff lint/format, both mypy modes, distributions and installed-wheel service/process checks passed. Independent review matched 68 prior schema exports, 147 export names and 58 installed locked package versions. Real configuration operations work before/during/after empty Runtime and independently of foreign/busy opposite-domain state. No backend/c2, launcher, HTTP, Task, Role or provider behavior changed. See [Local Control Service](LOCAL_CONTROL_SERVICE.md).

### LOCAL OPERATOR PROTOCOL - M1-05d2

Status: protocol and [operator implementation](LOCAL_OPERATOR.md) independently accepted on 2026-10-25.

Decision: expose eight explicit local configuration/control operations through the accepted d1 service, with complete immutable inputs, bounded strict UTF-8 JSON import, allowlisted ASCII JSON responses, stable exit categories and token/diagnostic-free Runtime projections. Separate command outcomes from non-atomic process/lock observations. Output loss never permits automatic retry, retargeting, cleanup or a claim that no write occurred.

Evidence: independent decision review inspected the actual service and Runtime models; ASCII/local-link/diff checks passed. No application test or new supported command is attributed to this documentation-only decision. HTTP/UI, Task submission/dispatch/cancellation, product Roles and providers remain gated. See [Local Operator Protocol](LOCAL_OPERATOR_PROTOCOL.md).

Implementation evidence: 24 focused and 915 final-source full-suite tests, locked sync, Ruff lint/format, both mypy modes (77 files), wheel/sdist and installed-wheel CLI/process smoke passed. Independent acceptance preserved all 68 public schemas and 147 exports. The runtime smoke matched 45 applicable pins and a separate wheel compatibility check matched 47 installed locked dependencies. An earlier existing c2 test race was separately stabilized without product changes; 38 c2 tests and a deterministic probe support that test-only delta. No Task Runtime, HTTP/UI, Role or provider is enabled.

### FIXTURE SUBMISSION SEQUENCE - M1-05e

Status: sequence and [e1 pure request implementation](SUBMISSION_CONTRACTS.md) independently accepted on 2026-10-25; the e2 catalog is independently accepted, while submission/preparation and dispatch remain open.

Decision: deliver pure bounded opaque request data before a separately reviewed submission catalog, cross-store preparation, dispatch-capable owner and operator transport. Pure envelope validation verifies encoding/digests and identity claims, not FixtureTaskSpec validity, actual configuration or execution authority. Existing EMPTY_OWNER_ONLY control cannot acquire dispatch through a flag. Shared-to-per-Task configuration history needs an explicit protocol because virgin configuration stores require revision 1 and consecutive CAS.

Evidence: independent decision review checked actual canonical encoding/fixture digest and revision prerequisites; ASCII/link/diff checks passed. No application test or Task behavior is attributed to the design. Only e1 contract implementation is approved by this decision. See [Fixture Submission Sequence](FIXTURE_SUBMISSION_SEQUENCE.md).

Implementation evidence: 8 final focused tests, Ruff/format and both mypy modes (79 files) passed. The unchanged production source passed 923 full tests before final test-only ASCII escapes and a stronger assertion; independent review accepted focused evidence for that delta, without counting a stopped redundant rerun. Wheel/sdist and source-external isolated opaque/genuine-payload smoke passed with 55 applicable locked packages. All 68 prior schemas and 147 exports remain, with one model/export added. No persistence or execution behavior is accepted.

### STANDALONE FIXTURE SUBMISSION CATALOG PROTOCOL - M1-05e2

Status: independently accepted storage protocol on 2026-10-25; the standalone backend is also independently accepted, without Task behavior.

Decision: retain bounded opaque e1 requests and exact original receipts in a Runtime-pinned standalone owned format, with atomic head/row registration, immutable submission and Project/Task uniqueness, fixed-watermark discovery and defensive row/index validation. A full catalog still returns exact originals. Catalog registration, summaries and cursors imply no Task creation, consumption or dispatch; later owners must revisit unresolved retained work. The future facade and dispatch mode remain separate gates.

Evidence: independent storage/recovery decision review checked ID uniqueness, outer encoding bound, replay/capacity ordering, cursor/runtime rules and corruption/crash acceptance criteria. ASCII/link/diff and explicit page-identity delta review passed; no application test is attributed to this protocol. See [Fixture Submission Catalog Protocol](FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md).

### STANDALONE FIXTURE SUBMISSION CATALOG - M1-05e2

Status: independently accepted on 2026-10-25; no Task preparation or dispatch.

Decision: retain at most 1024 immutable opaque requests with their original receipts in one Runtime-pinned SQLite catalog, application_id 1096111180. Exact replay precedes scoped uniqueness and capacity decisions; pages use a fixed watermark. Every operation validates the bounded small index, including its retained index_sha256 identity binding, before lookup or selection. Selected payloads are separately size/type/canonical/digest checked before use. The refinement prevents duplicated-ID drift from creating false absence without scanning unselected large payloads, within the stated same-UID trust boundary.

Evidence: 54 focused catalog/header tests and 955 full-suite tests, real process initialization/registration races and commit crashes, SQLite busy/full rollback, typed unavailable-parent and huge-timeout refusal, both mypy modes, locked tools/build, isolated wheel lifecycle smoke with 47 exact runtime pins, preservation of 186 prior exports and 78 schemas, ASCII/link/diff and independent persistence/recovery acceptance passed. The catalog grants no source-configuration validity or execution authority. See [Fixture Submission Catalog](FIXTURE_SUBMISSION_CATALOG.md).

### VALIDATED FIXTURE REGISTRATION FACADE PROTOCOL - M1-05e3a

Status: independently accepted decision on 2026-10-25; the bounded facade implementation is also independently accepted.

Decision: separate e3a full-spec/selected-configuration validation and retained registration from e3b per-Task history preparation. The new facade will receive an explicit ConfigurationStore read port and own only a lazily provisioned fixed submissions.sqlite path under a pinned safe local root. Structural spec/scope/digest checks precede exact lookup; an exact original is acknowledged before any clock/source read, including after clock rollback. New registrations additionally check current-time eligibility and exact source Project/snapshot equality. Direct opaque e2 entries still exist, so no registration receipt is a durable validation marker or Task permission.

Evidence: independent decision and repository consistency review accepted the retry ordering, read-only source call set, fixed-path/file identity and typed error boundaries. ASCII/local-link/diff checks passed; no application tests or new facade behavior are claimed. e3b needs a separate owned mapping, bounded history and partial-root/locking protocol; e4/e5 remain gated. See [Fixture Submission Service Protocol](FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md).

### VALIDATED FIXTURE REGISTRATION FACADE - M1-05e3a

Status: independently accepted on 2026-10-25, source `9f099b6`; no Task preparation or dispatch.

Decision: implement the accepted full-spec/source validation boundary over the unchanged opaque catalog, using explicit injected exact configuration reads and a lazy safe fixed-file mapping. Exact structural originals return before clock/source access. New IDs check full canonical identity, time eligibility and exact source Project/snapshot equality; cached use revalidates root and catalog identity. Defensive request/cursor dumps suppress serializer warnings so malformed escaped input cannot leak into normal warning output. Receipts and opaque inspection remain catalog facts, including for direct e2 entries.

Evidence: 37 focused and 992 final-source full-suite tests (730.91 s), locked tools/build, both mypy modes, source-external isolated wheel flow at selected revisions 1/2 with 47 exact runtime pins, unchanged 196 public exports/83 schemas, path-replacement/source/race/failure evidence, ASCII/link/diff and independent risk review passed. No existing schema/store/owner/operator/runner behavior changed. e3b per-Task history preparation remains separately gated. See [Fixture Submission Service](FIXTURE_SUBMISSION_SERVICE.md).

### FIXTURE CONFIGURATION PREPARATION PROTOCOL - M1-05e3b

Status: independently accepted decision on 2026-10-25; the configuration-only implementation is independently accepted.

Decision: prepare the selected 1..N immutable Project history and snapshot under a fixed Runtime/Project/Task hash mapping, with full source/target preflight, an immutable binding intent, recoverable pending-prefix publication and ordered existing configuration CAS writes. A synchronous context holds the child LocalOwnerLock across caller use, releasing the runner lock before yielding to avoid self-deadlock. Future e4 must add the outer Runtime lease, generation/dispatch checks and complete draining. Result/lease imply no execution authority.

Evidence: independent decision review and a disposable existing-lock handoff probe passed. Bounds, metadata/identity checks, partial-root/prefix recovery, no incomplete repair once execution files exist and source/target legacy exact-read limits are explicit. ASCII/local-link/diff checks passed; no preparation application behavior is claimed. See [Fixture Task Preparation Protocol](FIXTURE_TASK_PREPARATION_PROTOCOL.md).

### FIXTURE CONFIGURATION PREPARATION - M1-05e3b

Status: independently accepted on 2026-10-25; no Task creation or dispatch.

Decision: implement bounded exact Project history and selected snapshot projection under the accepted fixed Task mapping, immutable recoverable binding and retained child lease. Cached directories/files cannot disappear or change identity silently. Existing execution files require complete matching configuration; an owned-header preflight prevents initializing an empty configuration database before refusal. Initialized SQLite hot-journal recovery retains the unchanged backend behavior. Source and target exact reads retain their legacy materialization limits.

Evidence: 1035 full-suite tests (338.92 s) on unchanged production source plus 59 final focused tests after test-only additions, locked sync, Ruff lint/format, both mypy modes, wheel/sdist, source-external exact-lock real-history/reopen/lease smoke with 47 applicable runtime pins, preservation of 196 prior exports/83 schemas, ASCII/local-link/diff and independent risk acceptance passed. Actual publication/configuration-commit child exits and same/different Task process contention have focused evidence. e4 must supply global Runtime authority, generation/dispatch and draining before execution integration. See [Fixture Task Preparation](FIXTURE_TASK_PREPARATION.md).

### IMMUTABLE FIXTURE RUNTIME MODE PROTOCOL - M1-05e4a

Status: independently accepted e4a decision on 2026-10-25; the [standalone extension](FIXTURE_RUNTIME_MODE.md) is independently accepted.

The [mode protocol](FIXTURE_RUNTIME_MODE_PROTOCOL.md) separates explicit standalone fixture-mode journal support from dispatch retention, a separate owner process and whole-path acceptance. The existing mode metadata must be immutable expected identity inside each actual operation transaction. Empty-owner callers retain their default and refuse fixture journals; generic journal records remain caller claims, not Task execution or recovery authority. Independent decision review approved exact compatibility, operation-snapshot checks and the required implementation evidence. ASCII/local-link/diff checks passed; no new application behavior or test is claimed.

### STANDALONE IMMUTABLE FIXTURE RUNTIME MODE - M1-05e4a

Status: independently accepted on 2026-10-25; no fixture owner or dispatch.

Decision: the existing standalone control journal accepts an explicit immutable FIXTURE_DISPATCH identity while retaining EMPTY_OWNER_ONLY by default and the same owned format/schema. Each actual read/write transaction checks format and all bounded metadata before facts, replay, clock or mutation; cross-mode and cached identity drift fail closed. Existing empty-owner callers remain unchanged and refuse fixture files before spawn or registration. Journal operations remain data claims, not proof of Task cleanup or execution authority.

Evidence: 1103 final-source full-suite tests (335.54 s), 52 new and 159 combined focused tests, required locked tools/build, both mypy modes, source-external installed-wheel two-mode lifecycle/reopen/refusal smoke with 47 exact pins, prior 196 exports/83 schemas and structural checks passed independent risk acceptance. Actual initialization/mutation commit crashes, simultaneous same/different-mode creation, complete snapshot ordering, SQLite FULL rollback, import inactivity and empty-controller refusal are covered. e4b-d remain open. See [Fixture Runtime Mode Boundary](FIXTURE_RUNTIME_MODE.md).

### PURE FIXTURE DISPATCH INTENT PROTOCOL - M1-05e4b1

Status: independently accepted decision on 2026-10-25; the [pure intent implementation](DISPATCH_INTENT_CONTRACTS.md) is independently accepted, without persistence.

The [e4b sequence](FIXTURE_DISPATCH_SEQUENCE.md) approves only a strict frozen pure intent binding caller identity, original submission receipt, owner generation/control/START and prepared configuration claims to the existing Task-root mapping and full canonical hash. It checks syntax and internal identity, without IO, clock or authority. e4b2/3 storage/integration must separately resolve immutable attempts and observations, exact facts, recovery, bounded revisiting discovery and actual format/crash evidence. Independent decision and structural checks passed; no application test or execution behavior is attributed to the protocol.

### PURE FIXTURE DISPATCH INTENT - M1-05e4b1

Status: independently accepted on 2026-10-25; no persistence or execution.

Decision: implement the strict frozen direct-module intent model with complete normalized canonical digest, pure dependencies and exact existing preparation mapping. Original receipt, owner/control/START and configuration claims remain internally checked data; constructing or hashing the model does not verify retained facts or grant authority.

Evidence: 6 focused and 1109 final-source full-suite tests (332.16 s), required locked tools/build and both mypy modes, source-external installed-wheel genuine preparation/intent interoperability at selected revisions 1/2 with 47 exact runtime pins, unchanged 196 prior exports/83 schemas, structural checks and independent shared-contract acceptance passed. Import/construction inactivity and invented-claim limitations are explicit. e4b2/3 storage and e4c/d execution remain gated. See [Dispatch Intent Contract](DISPATCH_INTENT_CONTRACTS.md).

### IMMUTABLE DISPATCH INTENT RETENTION PROTOCOL - M1-05e4b2a

Status: independently accepted e4b2a decision on 2026-10-25; the [standalone backend](DISPATCH_INTENT_STORAGE.md) is independently accepted.

The [retention protocol](DISPATCH_INTENT_STORAGE_PROTOCOL.md) separates immutable intent/original-receipt storage from future observations and recovery semantics. It specifies bounded capacity/discovery, exact retry before clock/capacity, scoped uniqueness, an owned format with canonical small-index integrity and actual crash/concurrency acceptance. It retains pure claims without proving actual catalog/control/configuration/Task facts or granting a lease, consumption or dispatch. Independent decision review and structural checks passed, including explicit catalog-compatible pagination. No new application behavior is claimed. Observation/integration and owner decisions remain separately gated.

### LOCAL DEVELOPMENT BOOTSTRAP

Status: implemented as a local development launcher; M1-05 and M1-06 remain partial.

The executable `launcher.sh` validates its port/options before setup, uses the repository-pinned Python and `.venv`, runs `uv sync --locked`, clears Uvicorn-specific environment overrides, and execs Uvicorn through isolated Python mode bound only to `127.0.0.1`. The explicit app directory points at this checkout, not the caller directory. The minimal FastAPI app exposes process liveness at `/health`, technical docs at `/docs`, and explicitly reports that product Runtime is unavailable. Root redirects to `/docs`. Startup does not start Runtime, create tasks, connect providers, invoke models, or claim to be the required product UI.

Evidence: launcher argument/prerequisite tests, in-process app checks, and an offline locked launcher integration test from another working directory passed; the latter checked health/docs and SIGTERM exit. Full launcher tests and packaging results are recorded in the task context report. No external listener or provider/model request was used.


### IMMUTABLE DISPATCH INTENT RETENTION - M1-05e4b2a

Status: independently accepted implementation on 2026-10-25.

Decision: retain at most 1024 canonical immutable intents and original receipts
in a separate Runtime/mode-bound SQLite format, with exact replay before clock
or capacity, scoped uniqueness, complete bounded small-index integrity and
pinned-watermark discovery. All format/index decisions occur within the actual
transaction. No observation, lease, consumption, Task fact or dispatch authority
is created by retention. Existing intent schema, package exports, stores and
dependencies stay unchanged.

Evidence: 66 final focused tests and 1146 full-suite tests (467.21 s) on unchanged production source, locked sync, Ruff lint/format, both mypy modes (94 files), wheel/sdist, source-external isolated lifecycle/pagination/refusal/reopen smoke with all 47 exact runtime pins, preserved 196 public exports/83 schemas and original intent schema, structural checks and independent persistence-risk acceptance passed. The final deterministic checksum-test correction is test-only and passed the final focused/tool checks after the full suite. Real initialization/registration commit exits,
first-open and identity/scope races, rollback/time/capacity failures and selected
payload corruption are covered. Review corrected a hidden foreign-object SQL
LIKE wildcard and added literal-prefix and deterministic checksum regressions.
See [Intent Retention Backend](DISPATCH_INTENT_STORAGE.md).

### FIXTURE DISPATCH OBSERVATION PROTOCOL - M1-05e4b2b

Status: independently accepted e4b2b decision on 2026-10-25; the [standalone backend](DISPATCH_OBSERVATIONS.md) is independently accepted.

The accepted [observation protocol](DISPATCH_OBSERVATION_PROTOCOL.md) specifies retention of complete
original intent context and distinct observer/runner-return claims in a separate
bounded file, preserving the accepted intent format. It defines exact replay,
context binding, capacity, filtered watermark discovery and integrity/error/
crash evidence. Reports are data only, including reported CLOSED; absence is
ambiguous and neither proves no call/effect nor grants retry. e4b3 actual-fact
integration and e4c owner/dispatch remain separate gates.


### CALLER-REPORTED DISPATCH OBSERVATIONS - M1-05e4b2b

Status: independently accepted implementation on 2026-10-25.

Decision: a separate Runtime/mode-bound report store preserves complete original
intent/receipt context and separately identified observer/runner-return claims.
Registration retains originals with context/Task/submission integrity, exact
replay before clock and both capacity limits, complete bounded small-index
validation and filtered/unfiltered watermark pages. CLOSED remains a caller
report; no absence, report or receipt creates Task, ownership or retry authority.
Accepted intent/runner models, packages, dependencies and other formats remain
unchanged.

Evidence: 67 focused and 1189 final-source full-suite tests (418.95 s), locked sync, Ruff lint/format, both mypy modes (99 files), wheel/sdist, isolated source-external report lifecycle/filtering/context/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas and all 6 prior direct dispatch schemas, structural checks and independent persistence-risk acceptance passed. Real fixture-runner JSON interoperability,
concurrent first-open/report conflicts, commit exits, original-context and
selected/unselected corruption are covered. Review corrected summary filtering,
selected receipt sequence, per-intent read capacity and quoted DDL literal
comparison. Aborted pre-correction full testing is excluded. See
[Observation Journal](DISPATCH_OBSERVATIONS.md).

### HISTORICAL CONTROL FACTS - M1-05e4b3a

Status: protocol and additive history read independently accepted on 2026-10-25.

Decision: add an optional direct-module history port and two frozen models,
with exact global receipt cutoff and independently selected owner/command facts
from one read snapshot. Complete bounded selected chains retain semantic/head
validation and add strict global ordering and expected/global provenance for
every row, including post-cutoff history. The existing v1 format, public models,
exports and write semantics stay unchanged. The result is not a historical head,
active-owner proof or live fence. See [the protocol](RUNTIME_CONTROL_HISTORY_PROTOCOL.md)
and [implementation reference](RUNTIME_CONTROL_HISTORY.md).

Independent decision re-review resolved the missing per-chain expected/global
arithmetic rule. 84 combined focused and 1212 frozen full-suite tests (380.81 s), locked sync, Ruff lint/format, both mypy modes (101 files), wheel/sdist, source-external two-mode history/lifecycle/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas plus prior direct-module schemas, structural checks and independent persistence-risk acceptance passed.
No dispatch is approved.

### VALIDATED FIXTURE INTENT BINDING - M1-05e4b3b

Status: independently accepted on 2026-10-25.

The [binding context](FIXTURE_INTENT_BINDING.md) validates actual retained
original/preparation/configuration and historical owner/START facts before
immutable intent retention. It holds the child lease through caller use,
preserves normalized originals and cleans up without hiding the primary error.
There is no new durable format, validation authority marker or dispatch.

147 combined focused and 1235 frozen combined full-suite tests (425.43 s), locked sync, Ruff lint/format, both mypy modes (103 files), wheel/sdist, source-external real binding/replay/refusal/lease smoke at selected revisions 1/2 with 47 exact runtime pins, unchanged prior package exports/schemas and direct-module schemas, structural checks and independent risk acceptance passed.
The test-only helper repair fixes observed exists-before-content readiness
publication without changing product code. The observation-audit protocol is
independently accepted; its read-only implementation is independently accepted.

### FIXTURE OBSERVATION FACT AUDIT - M1-05e4b3c

Status: independently accepted on 2026-10-26.

The [read-only audit](FIXTURE_OBSERVATION_AUDIT.md) implements the accepted
[protocol](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md) within a live validated binding
context. It matches normalized retained original/report/observer identities,
exact initial and selected Task/Run inputs and immutable fixture execution pins.
CLOSED support also requires journal-verified closure and the matching exact
pinned Run and retained invocation fingerprint. Later claimed Run revisions
may exceed the closure pin while preserving the fixture pins.

BUSY remains caller-only and needs no execution ports. Waiting and pre-dispatch
cancellation reports receive scoped-revision support without certifying their
historical transient status. The audit creates no store or durable format,
samples no clock, performs no new writes or execution, and grants no retry or
dispatch authority. Existing bound/store validation retains its normal IO.
47 focused and 1282 frozen full-suite tests (364.63 s), locked sync, Ruff
lint/format, both mypy modes (105 files), wheel/sdist, source-external real
bound/report/closure/BUSY/refusal smoke at selected revisions 1/2 with all 47
exact runtime pins, preserved 203 package exports/85 schema exposures, 117 prior
direct schemas and all 49 existing source files, structural checks and
independent risk acceptance passed. The smoke uses development test helpers.
The combined e4b3 data-integration gate is subsequently independently accepted; e4c/d fixture owner/dispatch remain gated.

### FIXTURE JOURNAL DATA INTEGRATION - M1-05e4b3

Status: independently accepted on 2026-10-26.

The [combined gate](M1_05_E4B3_ACCEPTANCE.md) accepts the composed actual
catalog/preparation/configuration/control/intent/report boundary over the
individually accepted historical read, binder and audit. Original and observer
identities remain distinct; exact scoped revision and journal closure support
remain data, not current ownership, retry or dispatch authority.

The documentation-only acceptance reused unchanged-source 1282-test, locked
tool/build, external installed-wheel and preservation evidence from the audit.
Source/test/lock equality, structural checks and independent integration review
passed. No new application run or owner/process/drain behavior is claimed.
e4c still needs its separate fixed-root, live-action, recovery and drain protocol;
e4d, e5, cancellation, UI, Roles and live providers remain gated.

### WHOLE-FIXTURE-RUN CANCELLATION DRAIN - F05

Status: independently accepted on 2026-10-26.

A real blocked `_create_task` write showed caller cancellation could release
the runner lock before an offloaded SQLite write finished. The
[runner](FIXTURE_TASK_RUNNER.md#cancellation-drain) now shields one owned asyncio
Task covering the complete awaited run and cancellation-relay cleanup while
retaining that lock. Caller cancellation signals an internal cooperative event,
drains owned work even under repeated cancellation, then propagates
`CancelledError`. Caller events are never mutated; initialization occurs when
the owned Task starts so an event set while it was queued is preserved.

10 new cancellation cases, 134 frozen focused and 1292 frozen full-suite tests
(385.22 s), locked sync, Ruff lint/format, both mypy modes (106 files), wheel/sdist,
source-external installed-wheel blocked-write/BUSY/cancel/drain/re-entry smoke
with 47 exact runtime pins, preservation/structural checks and independent
lifetime-risk acceptance passed. Existing schemas/exports/formats and the
other 49 production source files are unchanged. There is no bounded hard-stop
guarantee, Runtime owner/STOP/dispatch or inferred Task cancellation closure.

### FIXED FIXTURE RUNTIME RESOURCES - M1-05e4c1

Status: protocol and [factory implementation](FIXTURE_RUNTIME_RESOURCES.md)
independently accepted on 2026-10-26, source `3ab92b0`.

The [protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md) fixes the Runtime source,
control, catalog, intent and report database paths before ownership/dispatch.
The explicit fixture-only factory requires all five files already provisioned,
preflights safe metadata and existing SQLite header identities before constructors,
composes the accepted backends/preparer/binder, and rechecks root/file identities.
It authorizes no creation, repair, owner lock, process or Task execution.

The protocol passed source/API/header and independent decision review. Its
implementation passed 40 focused and 1332 frozen full-suite tests (431.75 s),
locked sync, Ruff lint/format, standard and clean mypy (108 files), wheel/sdist,
source-external fixed-root preparation/binding/BUSY-report audit at selected
source revisions 1/2 with 47 exact runtime pins, preservation of all 203 package
exports/85 public schema exposures/118 direct schemas and 50 existing source
files, structural checks and independent filesystem/composition acceptance.
Review corrected retained-root disappearance classification; actual busy and
root-replacement probes passed. Namespace checks detect replacement at
validation points and do not eliminate SQLite path TOCTOU against a concurrent
malicious same-UID actor. The e4c2 owner/process protocol is subsequently accepted below; its implementation
is independently accepted below. The e4c3 dispatch/live-action/drain protocol remains required before e4d.

### FIXTURE OWNER CONTROL PROCESS - M1-05e4c2 PROTOCOL

Status: independently accepted decision on 2026-10-26; implementation tracked below.

The [protocol](FIXTURE_OWNER_PROCESS_PROTOCOL.md) defines a separate control-only
FIXTURE_DISPATCH owner over accepted fixed existing resources. An ephemeral
root/primary identity fingerprint binds parent registration to a fixed installed
isolated child. The child holds the real lease through current generation/
process/control checks, bounded discovery, eligible STOP and final cleanup.
It never dispatches Tasks or adopts empty-owner abandoned recovery policy.

Prior nonterminal owners block takeover even if their process is definitely
dead; terminal live/unknown process and retained intent/report journals also
block a new claim. Independent gate reads are checkpointed, not atomic or
execution authority. Pending submissions/configuration remain available.
Separate e4c3 execution/reconciliation acceptance must replace the deliberately
empty execution-journal startup gate before dispatch can exist.

Actual resource/control/list/process APIs, CAS/budget/STOP-proof semantics,
source/format preservation, ASCII/local links/diff and independent decision
review passed. No application test, fixture process, manual repair or Task
settlement is claimed. EMPTY_OWNER_ONLY behavior remains unchanged.

### FIXTURE OWNER CONTROL PROCESS - M1-05e4c2 IMPLEMENTATION

Status: independently accepted on 2026-10-27; control-only fixture ownership.

The [direct-module controller](FIXTURE_OWNER_PROCESS.md) opens accepted fixed
existing fixture resources and registers immutable START/STOP commands before
launch or observation. Only an eligible START may launch the fixed installed
isolated Python child. The child checks the root/primary-file fingerprint,
retains the real owner lease and rechecks current generation, process, command
and resource identity at transition/retry boundaries. STOP holds that lease
through durable confirmation and synchronous cleanup; signal or uncertainty
uses conservative recovery facts while a safe write remains possible.

No prior nonterminal fixture owner is taken over, even with an absent process.
Terminal live/unknown processes and retained intent/report history also block
claim. The implementation never consumes pending submissions or invokes Task
preparation, execution, providers or models. Existing EMPTY_OWNER_ONLY policy,
formats, public exports and supported operator commands are unchanged. e4c3
execution/reconciliation/drain, e4d acceptance and M1-05f remain separately gated.

Evidence: 39 focused and 1371 frozen full-suite tests (360.72 s), locked sync,
Ruff lint/format, standard and clean mypy (110 files), wheel/sdist and a
source-external runtime-only installed-wheel lifecycle/replay/restart/refusal
smoke with 47 exact locked runtime pins passed. All 203 prior package exports,
85 public schema exposures, 118 direct schemas and 51 source files are preserved.
Independent process/lifetime/authority acceptance and structural checks passed.
Review corrected late confirmation of an exact retained eligible BEGIN_STOP
proof after deadline; an explicit regression verifies the actual journal path.
Early STOP before READY and malformed escaped-command pre-IO probes passed.

### FIXTURE DISPATCH INTEGRATION - M1-05e4c3 SEQUENCE / e4c3a PROTOCOL

Status: independently accepted sequence and e4c3a decision on 2026-10-27; the
[e4c3a implementation](FIXTURE_TASK_RESOURCES.md) is independently accepted on
2026-10-28.

The [sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md) separates safe existing
per-Task audit resources, one owned asynchronous visit and installed owner
integration. Ordinary store constructors can initialize absent files, while
OfflineRunDriver also opens checkpoint state. Neither is an absence/closure
probe. The exact [e4c3a resource contract](FIXTURE_TASK_RESOURCES_PROTOCOL.md)
therefore requires a live preparation context and all-file preflight before
opening the five existing business backends. It adds no Task/Run/report write,
Runtime ownership, dispatch or takeover authority. Later visit/invocation/action
checks and STOP with complete lifetime draining need separate protocols.

Actual store/format/helper APIs, strict live-handle pins, complete preflight,
constructor wiring and accepted preparation-error precedence passed independent
decision review. Source/tests/lock/toolchain remain unchanged; structural
ASCII/local-link/diff checks passed. No application test or execution behavior
is claimed. Only e4c3a implementation may be assigned from this decision.

### FIXTURE OWNED VISIT - M1-05e4c3b PROTOCOL

Status: independently accepted decision on 2026-10-28, amended twice by the
lead (START fact from control history; optional owner control lock); the
[implementation](FIXTURE_OWNED_VISIT.md) is independently accepted on 2026-10-28.

The [owned visit protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md) composes the
existing runner without changing it. Because the bridge marks an invocation
DISPATCHED before calling the adapter, a refusal raised there would create an
unresolvable reconciliation state. A closed admission at the adapter or action
boundary is instead delivered as cooperative cancellation to the actual fake
adapter, whose own CANCELLED result is recorded. A one-way admission latch,
registered private events and a shielded offload primitive keep every check,
registration and audit inside the visit's drained lifetime. The visit accepts
only same-owner originals and unused observation IDs, retries nothing and
resolves no ambiguity. A post-mark STOP therefore closes the Task as CANCELLED
through a genuine receipt; M1-05f must revisit that before live providers.

### FIXTURE OWNER DISPATCH - M1-05e4c3c PROTOCOL

Status: independently accepted decision on 2026-10-28; no implementation.

The [owner dispatch protocol](FIXTURE_OWNER_DISPATCH_PROTOCOL.md) keeps the
installed owner synchronous and adds one dispatch lane: a single worker thread
that mints or reuses its own original, binds it and runs one visit on an event
loop and executor it owns and shuts down without timeout. STOP commits
BEGIN_STOP, closes admission, drains the worker without deadline, then
confirms; signals and failures drain before REQUIRE_RECOVERY and lease
release. Dispatch is single-generation: the empty-journal START gate stays,
and retained-history restart with abandoned-generation recovery is a new e4c4
gate required before e4d. Discovery rescans the catalog with an in-memory
ledger; transient storage contention never forces recovery.

### FIXTURE OWNER DISPATCH - M1-05e4c3c IMPLEMENTATION

Status: independently accepted on 2026-10-29, source `d784118`. The
[implementation](FIXTURE_OWNER_DISPATCH.md) composes the accepted owned visit
inside the installed owner with one dispatch lane, bounded discovery, an
in-memory retry ledger and complete drain before STOP/recovery/lease release.
Independent focused checks passed 187 tests; the frozen full suite passed
1656 tests (736.39 seconds). Locked tools, both mypy modes, build and an
external installed-child smoke with all 47 exact runtime pins passed.
The empty-history START/READY gates remain: retained-history restart and
abandoned-generation handling require e4c4 before e4d acceptance.

### FIXTURE HISTORY RESTART - M1-05e4c4 PROTOCOL

Status: independently accepted decision on 2026-10-29, baseline `18bc171`;
implementation remains open. The [protocol](FIXTURE_HISTORY_RESTART_PROTOCOL.md)
requires bounded exact history inventory and direct journal closure bound to
the original spec before any restart. An absent nonterminal prior owner can
then be reconciled by existing RecoverAbandoned/ClaimStart transitions, without
impersonating its acknowledgments. Missing or ambiguous execution facts still
block startup; no old runner/provider invocation or fabricated report is
authorized. Source/API, context/process/CAS/deadline and structural decision
review passed; no application behavior or test acceptance is claimed.

## 2. Proposed implementation mechanisms

These are concrete starting designs, not additional accepted product scope. Each proposal maps to Section 15 of the specification, whose numbered gates are referenced below as G1 through G10.

### P01 - Local Control Plane and one Runtime owner

Status: local-development design accepted in M0-06; implementation remains unverified. Gates: G1, G6. See [Local Runtime Lifecycle](LOCAL_RUNTIME_LIFECYCLE.md) for generation, command, owner and containment requirements.

Start development with a local-only Control Plane and a separately controlled Runtime process. Keep the UI reachable while Runtime is stopped. Persist task commands/requests rather than relying on an in-memory queue as the only record. Runtime owns execution-state transitions; Control Plane owns configuration editing and submission/control requests. A unique owner identity prevents duplicate Runtime starts from executing the same task.

Validate clean shutdown, interrupted startup, duplicate start requests, and restart with an orphaned child process. Binding address, launch/supervision details and supported OS must be selected before shipping; this proposal does not authorize remote exposure. Avoid coupling the scheduler to the number of web server workers.

### P02 - Typed boundaries and explicit compatibility

Status: schema foundation accepted in M0-02/03; live adapter behavior remains proposed and unverified. Gates: G2, G9, G10. Validate provider-specific behavior in M0-04 before live execution.

Use versioned typed records for adapter capabilities, execution requests, normalized events/results and failure categories. Keep raw diagnostic output outside authoritative state and redact it. Required capability missing means preflight failure, not silent approximation. Freeze concrete IDs, schemas and error semantics in the first contract change; do not invent provider flags before checking the selected version.

Separate task acceptance from a provider's exit code or final message. A result references the task-specific validation evidence and artifacts. Native CLI sessions cannot be the portable cross-provider context format.

### P03 - Journal-first recovery across two persistence responsibilities

Status: candidate protocol passed the bounded M0-05 fake experiment; production mechanism remains proposed. Gates: G5, G6. Do not rely on product recovery before M1-04 integration and evidence.

Use durable step/attempt/action identities that survive graph replay. Persist intent and authorization context before dispatch; persist the operation result/receipt before accepting its graph checkpoint; then reconcile the task status and checkpoint reference. Do not assume the checkpointer and TaskStore share one transaction merely because both use SQLite.

Recovery cases to prove:

| Observed state after restart | Proposed response |
| --- | --- |
| Durable success receipt, graph behind | Reuse the validated recorded result under the stable operation identity; do not execute the effect again |
| Dispatched intent, no trustworthy outcome | Reconcile through the external system or stop for a decision; never blindly retry |
| Checkpoint points to unavailable/inconsistent action record | Stop and diagnose the inconsistency before dispatching more work |
| Business task status is behind a consistent receipt/checkpoint pair | Repair the projection using the defined recovery protocol |

LangGraph can retain a successful node result in pending writes before the final checkpoint. Resume may reuse it without rerunning the action node. Validate pending/effective success against the durable journal receipt and recheck the final checkpoint and receipt before projecting completion; raw checkpoint channel values alone are insufficient. The M0-05 [experiment](research/RECOVERY_PROTOTYPE.md) demonstrates this case.

A CLI turn may make partial filesystem changes before failing. Preserve the workspace/artifact evidence and classify the outcome before switching providers. A new attempt ID must not be used to conceal a replay of the same unknown operation.

### P04 - Snapshot context, live authorization

Status: proposed mechanism for accepted safety behavior. Gates: G3, G4, G9.

Pin instruction/configuration and immutable extension identities for reproducibility. At every applicable action and on resume, intersect the planned permissions with current restrictions and valid approval scope. Bind approvals to normalized action arguments and execution identity; changing the action, expiry or revocation invalidates the grant. Do not auto-expand old runs when a new configuration grants broader access.

Select the actual sandbox/tool mediation and secret-storage mechanism only after tracing every execution route. Untrusted code in the same privileged interpreter cannot be assumed isolated by a manifest. Provider launch permission is not blanket permission for nested shell, plugin, MCP or model actions.

### P05 - Capacity claims and workspace ownership

Status: proposed. Gates: G6, G7, G8.

Use durable atomic claims for tasks and shared profile/bucket capacity, with owner identity and an explicit expiry/recovery protocol. Begin at bounded concurrency; a semaphore local to one request is not a cross-task ownership protocol. Validate process identity before killing an apparently orphaned PID.

Serialize conflicting Runtime workspace writes until a separately verified isolation/integration design exists. Distinct developer worktrees are mandatory for developing this repository; the product's own worktree/serialization policy is a separate contract. Keep database transactions short and avoid assuming SQLite provides concurrent writers. If WAL is selected, verify local-filesystem placement and the actual SQLite version before enabling it. [SQLite WAL documentation](https://sqlite.org/wal.html).

### P06 - Evidence-based quota observations

Status: proposed. Gates: G2, G8. Prior source evidence: [Quota Reference](research/QUOTA_REFERENCE.md).

Record observation time, source, freshness, provider/version, shared quota identity, allowance state and optional usage/reset hints. Distinguish measured values from estimates and unknown values. A read-only refresh must never secretly start a model turn. An explicit diagnostic/model probe has separate authorization and may consume quota.

Treat a reset timestamp as a candidate wake-up time, followed by a fresh supported availability check. Do not equate a display countdown with proof of recovery. Preserve `UNKNOWN` when fields are absent; avoid treating every provider error as quota exhaustion. Numeric reserve policies apply only to sufficiently reliable data and remain best effort.

Polling cadence, jitter/backoff, fairness and exact unknown-state behavior require a versioned scheduler contract and fake-clock tests. Do not lock in the prior prototype's cache durations, profile order or field interpretation as provider guarantees.

### P07 - Context assembly and extension activation

Status: proposed. Gates: G9, G10.

Resolve only Harness-owned instruction sources, with an explicit ordinary-instruction conflict rule and a preview of the resulting context. Package the smallest relevant skills within the configured budget; reject contradictory required/forbidden settings and explain dependency or overflow failures. A learned/LLM-assisted selector, if later chosen, must expose its resource and spending implications.

Validate an extension's manifest, dependency/permission requirements and immutable artifact identity before activation. Activation is explicit per project. Introduce this boundary with the first real extension, not later with factories. Changing a catalog entry cannot replace bytes pinned by an existing run.


## 3. Decision acceptance protocol

For a proposal, capture the bounded question, alternatives and tradeoff, chosen mechanism, affected contracts, experiment/check results, failure handling and migration consequences. Record acceptance explicitly; do not rename an untested proposal as a proven guarantee.

Routine reversible technical choices can be resolved by the development team with evidence. Product Role definition, first-release selection, visual direction, scope changes and promotion into main require the user's participation as specified. Unrelated safe work may proceed while a decision is pending.

## 4. External technical evidence

Reviewed during preparation on 2026-10-23. These sources inform the experiments; they do not establish compatibility of an unselected dependency version.

- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence): graph checkpoints and application stores have different responsibilities. Harness TaskStore is a separate business contract, not an automatic guarantee of the library.
- [SQLite WAL](https://sqlite.org/wal.html): assess writer serialization, local shared-memory requirements and operational constraints before choosing journaling configuration.
- [DORA: Working in small batches](https://dora.dev/capabilities/working-in-small-batches/): supports early feedback and independently checkable change boundaries.
