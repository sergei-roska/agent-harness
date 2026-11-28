# M2 Developer to Reviewer/Tester workflow proposal

Status: independently reviewed and user-approved on 2026-11-10. This document defines the M2-W2
workflow contract, including the accepted round policy below. Implementation status (2026-11-28):
offline fake-Role components in slices 1-5 are implemented (MASTER_PLAN sections 321 and 332), but
integrated durable-store recovery for cross-Role verdict/request/handoff, cancellation, revocation
and restart evidence remains open; W2 is not accepted. Accepted A01 was amended on 2026-11-24: the
ProductRunner loop derives workflow state from the stores on each visit. A Product LangGraph graph
and checkpoint projection are superseded and are not required unless a later decision justifies
them. This proposal does not activate either Role or authorize any Task or live provider use.

The proposal builds on the individually approved [Reviewer/Tester v1](roles/reviewer-tester.md),
the [M2 runner design](M2_RUNNER_DESIGN.md), the [PRODUCT closure rules](PRODUCT_CLOSURE.md), and
the [M2 delivery plan](M2_DELIVERY_PLAN.md). The accepted Product workflow follows A01's
store-derived ProductRunner path; the offline graph bridge remains relevant only to fixture paths.

## Purpose and boundary

The workflow sequences one Product Task through its pinned Developer and Reviewer/Tester Roles.
The Reviewer/Tester checks one immutable Developer result against the Task's written acceptance
criteria and retained verification evidence. An actionable REJECT returns its findings to the
Developer for bounded rework. The user's existing review decision remains the only acceptance
that can complete the Task.

This proposal covers role ordering, review-round limits, durable verdict evidence, store
reconciliation, and stop conditions. It does not register or activate a Role, add a catalog entry,
create a calibration Task, authorize live provider use, add UI, or change the fixture Task path.
W2 acceptance remains subject to integrated recovery evidence and its P3, R1, T1 and per-Role
activation dependencies.

## Binding behavior

- Use only the Role and Agent revisions in the Task's exact configuration snapshot. Recheck current
  authorization and restrictions before each Attempt. A pinned snapshot cannot preserve revoked
  permission.
- Run the Reviewer/Tester against a read-only snapshot of the exact Developer result commit. The
  accepted Role has no shell or check runner by default, no write access, no network, and no external
  action tools. Do not grant more capability through the workflow.
- Give the Reviewer/Tester only the accepted scoped inputs: Task and criteria, pinned Project
  instructions, Developer report, changed-file diff, verification evidence, and earlier findings for
  this Task. Do not include secrets, unrelated Projects, ambient configuration, or unscoped files.
- The Reviewer/Tester cannot edit the workspace or Task, change the result, select another Role, or
  close the Task. Findings return to the Developer as workflow input.
- A Reviewer/Tester APPROVE is an internal verdict. It does not create a TaskReviewDecision,
  USER_REVIEW report, Task closure evidence, or user acceptance. The user still reviews the exact
  latest result and records the existing APPROVED or REJECTED decision.
- Use the existing Task states. Keep the Task RUNNING while the internal role sequence is active.
  The ProductRunner must defer the WAITING_FOR_APPROVAL transition until the internal sequence
  ends. Do not reopen the user review wait to dispatch the Reviewer/Tester.
- Enter WAITING_FOR_APPROVAL only after an internal APPROVE, an exhausted review limit, an unchanged
  Developer result after REJECT, or a semantic report-validation failure from a settled successful
  Reviewer Step. At that boundary every Attempt must be terminal and the last Step must be COMPLETED,
  as required by PRODUCT closure. A failed or cancelled Step follows the existing runner outcome;
  it does not enter user review. An ambiguous or contradictory Task, Run, invocation, artifact or
  store fact remains RECOVERING and cannot enter user review.
- The generic Task transition table permits WAITING_FOR_APPROVAL to RUNNING, but that transition is
  not dispatch authority. The Product runner and owner must refuse any dispatch from that state until
  the exact TaskReviewDecision is durably stored and existing review recovery rules are satisfied.
- Existing Task attempt, turn, authorization, quota, cancellation, recovery and process-use limits
  remain authoritative. The workflow does not enlarge them or retry an ambiguous provider effect.

## Accepted review-round policy

A completed review round is one validated, durably retained Reviewer/Tester verdict against one
specific Developer result. An Attempt that is waiting, failed before producing a report, cancelled,
or unresolved does not count as a completed round. It remains subject to existing Attempt retry,
quota and recovery rules.

| Decision point | Proposed default | Meaning |
| --- | --- | --- |
| Maximum completed review rounds | 3 per Task | The initial review plus at most two Developer rework returns. |
| APPROVE | Stop automated role work and enter WAITING_FOR_APPROVAL | The user reviews the exact result. |
| REJECT with rounds remaining | Return actionable findings to the Developer | Require a new result commit and result digest before another review round. |
| REJECT on round 3 | Stop automated role work and enter WAITING_FOR_APPROVAL | Retain the rejected result and findings for the user's decision; do not dispatch another Developer Attempt. |
| REJECT with no changed result | Stop automated role work and enter WAITING_FOR_APPROVAL | Do not spend another Reviewer turn on the same commit and result bytes. |
| Malformed or semantically mismatched report from a settled successful Reviewer Step | Retain a diagnostic validation artifact and enter WAITING_FOR_APPROVAL only when all Attempts are terminal and the last Step is COMPLETED | The exact Developer result remains available for direct user review; record that no valid Reviewer/Tester verdict exists. Never treat malformed output as APPROVE or REJECT. |
| Failed or cancelled Reviewer Step | Follow the existing runner outcome | Do not count a review round or move the Task to user review unless a later terminal state has a COMPLETED last Step. |
| Contradictory durable Task, Run, invocation or artifact facts | Keep the Task RECOVERING | Reconcile exact evidence before user review or any new dispatch. |
| Ambiguous Reviewer Attempt | Keep the Task RECOVERING | Require normal exact process/effect reconciliation before any continuation. |

The existing per-Task model-turn cap still applies to both Roles. A limit reached under the existing
runner policy retains its existing terminal behavior; the three-round proposal is not an extra turn
budget.

## Durable facts and ordering

TaskStore and the exact Run execution history remain authoritative for business state. The provider
invocation journal remains authoritative for provider dispatch and responses. Artifact metadata and
verified bytes remain authoritative for report identity and content. On each ProductRunner visit,
derive the next workflow state from these stored facts; in-memory loop state cannot authorize a
transition, count a verdict, or trigger a dispatch by itself. A Product graph/checkpoint projection
is superseded by accepted A01 and is not part of this contract.

The workflow uses typed, canonical artifacts declared in Task validation references and exact Run
history:

1. A successful Developer Step checkpoints the workspace and publishes its Product change report.
   The report pins the branch, base commit, result head commit, diff summary and final message.
2. Before creating a Reviewer/Tester Step, publish a canonical review-request artifact. It binds the
   Project, Task, Run, Task input digest, review round, exact Developer result reference and digest,
   result head commit, Reviewer/Tester Role and Agent revisions, and workflow version. Retain it as a
   Task validation artifact and in the Run's artifact history.
3. Use a new cross-Role handoff writer for both Developer-to-Reviewer and Reviewer-to-Developer
   transitions. It requires the current Task to be RUNNING, the source to be the last COMPLETED Step,
   every source Attempt to be terminal, and the exact target Agent to resolve from the pinned
   snapshot. A Developer-to-Reviewer handoff requires the matching review request artifact. After
   a prior REJECT, it also requires a new Developer result commit and digest that differ from the
   rejected result. A Reviewer-to-Developer handoff requires a valid REJECT report against the current Developer
   result and remaining rounds; the new result does not exist until that rework Step runs. Do not use
   the existing same-Role quota SWITCH operation for either transition.
4. Retain canonical handoff bytes, then append the matching handoff ArtifactRecord and exactly one
   PENDING target Step in a single compare-and-swap Run-bundle write. The Task validation reference
   is declared on the next visit; this Run-first ordering replaces the earlier Task-first proposal
   (MASTER_PLAN section 332). Cancellation also verifies and repairs missing workflow validation
   references before terminal projection without dispatching. Use a stable handoff identity and
   target Step ID. A
   retry with the same identity reads back and compares the exact source Step, target Agent, artifact
   digest, decision and round; an exact committed replay returns that Step, while any conflict blocks
   progress. Task, artifact and Run writes remain separate and require explicit crash reconciliation.
5. Create the Reviewer/Tester Attempt from the Task's pinned snapshot. The request artifact and exact
   read-only result snapshot are the inputs. Dispatch remains behind the existing owner, Task lock,
   process-use, authorization and invocation-journal gates.
6. After a settled successful Reviewer Attempt, validate the round in the response and use the
   runner's stored Task, Run, Role revision, request artifact, result reference, result digest
   and head commit to bind the canonical report, ignoring any echoed request or result identities.
   The report carries exactly one APPROVE or REJECT verdict, criterion-linked findings, reviewed
   checks, criterion-to-evidence mapping, and limits. Persist its bytes and metadata, declare it in
   the Task validation references and Run history, then derive the next outcome from those durable
   facts on the next runner visit. A malformed or semantically mismatched response is retained as a
   diagnostic, not a verdict; it may
   enter user review only if the Reviewer Step is COMPLETED and all Attempts are terminal. Durable
   identity contradictions remain RECOVERING.
7. Give each request, handoff and report a deterministic identity. Request identity binds Task, Run,
   round and Developer result; handoff identity binds the source Step, target Role/Agent, disposition
   and round; report identity binds the Reviewer Step/Attempt. A retry must reopen and compare the
   exact prior bytes and metadata; changed bytes under the same identity are a conflict. Report
   publication and Task/Run writes are separate operations and must be reconciled, never assumed
   atomic.
8. Derive the current round, target result and next action from the Task journal, Run bundle, pinned
   snapshot, invocation records and exact request, handoff, report or diagnostic artifacts. A
   missing or inconsistent artifact, Attempt, Role binding or result commit blocks dispatch and
   requires recovery. No graph checkpoint or cached workflow state may supply missing authority.

The Reviewer/Tester report uses a distinct REVIEWER_ROLE report kind. It is not the existing
USER_REVIEW report or the Task's immutable user review fact. The latest Developer change report
remains the object of user review and Task closure.

## Recovery and failure rules

- A crash before the review request artifact is committed leaves no Reviewer/Tester authority. The
  next ProductRunner visit derives the same request from the retained Developer result and retries
  only the same idempotent request write.
- A crash after the request artifact but before Reviewer dispatch reuses that exact request and
  registers or dispatches only under a fresh valid owner admission and normal invocation rules.
- A dispatched Reviewer Attempt without a settled receipt remains unresolved. Recovery may prove
  an exact no-dispatch result or settle the retained response; it must never infer that a missing
  response means no effect or issue a second turn.
- A settled report retained before a crash is read back and validated on the next visit, without
  another Reviewer Attempt. The runner reconstructs its next action only from exact authoritative
  Task, Run, invocation and artifact facts.
- A REJECT report and its handoff artifact are durable before the Developer rework Step is
  appended. If the Developer does not produce a different result commit and digest, stop the
  automatic loop as described in the round table.
- A cross-Role Step write that committed but lost its acknowledgement is found by its stable
  handoff identity and exact Step ID. Re-entry does not append a duplicate Step. A missing source
  Step, wrong target Agent, changed report, extra Step or ambiguous Run head blocks the workflow.
- A semantic report-validation error from a successful, settled Reviewer Step can be presented for
  user review only after a diagnostic artifact is retained and PRODUCT closure preconditions hold.
  A failed/cancelled Step or conflicting durable identity does not use this path.
- Cancellation, STOP, revocation, stale Role or profile configuration, quota wait and recovery
  follow their existing gates. An admitted provider operation drains through its exact response
  receipt and terminal Attempt/Step before STOP is confirmed. A Reviewer report is a later local
  projection: if the receipt is `RECEIVED` and its Step is complete when STOP is observed, retain
  those exact facts and publish the canonical report on a later freshly admitted visit. Until that
  report is validated and published, the review round is incomplete and its verdict is not
  displayable as final. A stopping generation cannot dispatch another review or Developer Attempt;
  a new generation rechecks current Role, profile, quota and permission gates before dispatch.

## Proposed acceptance evidence

The protocol was independently reviewed and the user approved its round count and exhaustion
policy on 2026-11-10. Integrated W2 acceptance remains open. Evidence should use fake Role/provider
fixtures and cover:

- the fixed Developer then Reviewer/Tester order and exact Task/Role/revision/input binding;
- immutable read-only review context and mechanical refusal of write, shell and network tools;
- durable request and report identities, report parsing, criterion mapping, exact result digest and
  commit binding, replay and conflicting-byte refusal;
- each crash point around review request, Reviewer Attempt dispatch/response, report publication,
  Task/Run reference writes and Developer handoff, including exact replay and RECOVERING outcomes;
- round counts, two rework returns, the third REJECT, unchanged-result refusal, malformed reports,
  closure preconditions for the user-review boundary, and user review remaining mandatory after
  internal APPROVE or REJECT;
- cross-Role handoff preconditions and single-CAS target Step creation, exact replay after a lost
  acknowledgement, conflicting handoff refusal, and preservation of the existing same-Role quota
  SWITCH semantics;
- cancellation, STOP drain, quota, revocation, restart, unresolved process evidence and no duplicate
  dispatch or unbounded loop.

No evaluation or calibration Tasks are part of acceptance. A real Reviewer/Tester Task is possible
only after the separate Role activation, live admission and user Task authorizations.

## Accepted user decisions

Approved on 2026-11-10:

1. A maximum of three completed Reviewer/Tester rounds per Task: one initial review and at most two
   Developer rework returns.
2. After a third REJECT or an unchanged result, stop automatic calls and return the latest result to
   WAITING_FOR_APPROVAL for the user's decision. Do not make another automatic provider call.

The mandatory user review, read-only Reviewer/Tester snapshot and Role permission boundaries are
already part of the individually approved v1 definition and are recorded here as binding inputs.

## Implementation slices

The sequence below records the original implementation boundaries; it adds no behavior to the
approved contract above. Slices 1-5 have offline implementation evidence in MASTER_PLAN sections
321 and 332, but component checks do not establish integrated W2 acceptance. Cross-Role verdict,
request and handoff recovery, cancellation, revocation and restart evidence remain open under the
P3, R1 and T1 dependencies. Live operation remains separately gated by S2, each Role's activation
and explicit Task authorization.

1. Pure round model (implemented). Boundary: `contracts/reviewer_workflow.py` (typed fact
   values, fixed round policy) and `core/reviewer_workflow.py` (event-sourced state, legal
   transition function, exact replay, cancellation/STOP handling, closure authorization). Result:
   illegal transitions, a fourth round, a third rework return, a Reviewer-authored result and
   closure without the stored user review are refused. Checks: table-driven transition tests,
   replay versus conflict tests, a bounded exhaustive search and a seeded random walk over the
   round bounds. The model is not itself dispatch authority.
2. Canonical artifacts and identities (implemented offline). Boundary: canonical bytes, decoders
   and golden digests for the review request, handoff, REVIEWER_ROLE report and diagnostic
   artifacts, plus deterministic request, handoff and report identities as in "Durable facts and
   ordering" items 2, 4 and 7.
   Result: a verified artifact decodes into the slice 1 fact values and a changed byte under the
   same identity is refused. Depends on slice 1 and the passive Reviewer/Tester Role v1.
3. State derivation and reconciliation (implemented offline). Boundary: a pure function that
   rebuilds the slice 1 state only from loaded Task journal, Run bundle, pinned snapshot, invocation
   records and verified artifacts, mapping contradictions to RECOVERING. It maps the slice 1
   `ContradictoryEvidenceError` to RECOVERING and enforces the Step-identity author guard: the
   author of a result or verdict is the pinned Agent of the stored Step, never the self-declared
   `author_role` of a fact. Depends on slices 1 and 2, P3 and R1.
4. Cross-Role handoff writer (implemented offline). Boundary: the single compare-and-swap
   Run-bundle write that appends the handoff ArtifactRecord and exactly one PENDING target Step,
   with exact replay after a lost acknowledgement and refusal of conflicting handoffs; the
   same-Role quota SWITCH is unchanged.
   Result: no duplicate Step and no partial write under injected failure. Depends on slices 2 and 3.
5. ProductRunner role-boundary outcome (implemented offline). Boundary: the runner outcome that
   defers the WAITING_FOR_APPROVAL transition until the internal sequence ends, the user-review
   boundary entry with the PRODUCT closure preconditions, and the dispatch refusal from
   WAITING_FOR_APPROVAL
   until the exact TaskReviewDecision is stored. The single-Step runner stays reusable. Result:
   a fake Developer then Reviewer/Tester run reaches user review in every boundary case of the
   round table. Depends on slices 3 and 4 and T1.
6. Product graph and checkpoint projection (superseded by accepted A01). A Product LangGraph
   workflow is not required. The ProductRunner visit loop derives each next action from persisted
   Task, Run, invocation and artifact facts. No graph checkpoint implementation or graph-specific
   acceptance is implied by this proposal.
7. Live gating. Boundary: owner admission, process-use, authorization, quota and per-Role
   activation gates for the Reviewer/Tester and Developer Attempts. This proposal does not
   authorize a live Task; any live use requires separate Role activation, S2 admission and explicit
   user Task authorization. No calibration Task is part of acceptance.

Slice 1 reading of the contract (conservative where the text is silent):

- A result with the same head commit as any earlier reviewed result is unchanged, whatever its
  digest: the digest covers the report text, so this is the normal no-code-change case, and it
  enters the user-review boundary. An equal digest with a different commit, or an artifact
  identity reused for a different kind or content, is contradictory (RECOVERING territory). A
  rework result must come from the handoff's target Step, and Step, Attempt and artifact
  identities are never shared between kinds or between the Developer and Reviewer sides. Later
  requests keep the Role, Agent, input digest and version of round 1.
- A verdict that settles while STOP drains an admitted Attempt is retained as the exact response
  receipt with its terminal Attempt and completed Step. It is not a completed review round until
  the canonical report is validated and published; that projection may wait for a later fresh
  admission. No review request or rework handoff is authorized in the stopping generation. STOP
  after the stored user review is a recorded drain signal. Cancellation is terminal and is refused
  after the stored user review. Neither counts a round.
- Reaching the user-review boundary needs only the facts above; the Task state write itself and
  its PRODUCT closure preconditions are slice 5.
