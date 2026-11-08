# Product quota-wait index reconciliation protocol

Status: accepted contract. ProductRunner page discovery and locked due-visit revalidation are
implemented. The separate durable observer-retry implementation is accepted offline in
[MASTER_PLAN section 199](MASTER_PLAN.md#199-m2-r1-durable-quota-observation-retry-implementation-accepted-offline-2026-11-08).
Runtime owner, scheduler, timer, provider dispatch and live quota action remain open. The TaskStore
remains authoritative for Task identity and lifecycle.

## Product behavior this supports

On 2026-11-06 the user specified a fire-and-forget chat workflow: submitting a Task starts durable
work that continues when the chat window is closed; a quota failure automatically moves work to
another eligible account; when all configured eligible accounts are quota-blocked, the Task waits
and resumes automatically after a fresh availability check. No manual resume is required for a
quota wait. The owner must preserve the same Task/Run and use the existing safe recovery path; this
page protocol is only one prerequisite and does not implement that owner.

Quota reset hints are not proof of availability. On wake-up the runner checks every configured
eligible account under current restrictions. A provider or authorization error is not silently
reclassified as a quota wait. Questions answerable from the Project's code or documentation do
not block for user input; genuinely unresolved user-owned questions may be surfaced in chat.

## Purpose and authority

Before this slice, ProductRunner discovered due quota waits by enumerating quota-wait filenames,
so a Task in `WAITING_FOR_QUOTA` with no file was invisible. Reconciliation now discovers Tasks
from `TaskStore.list_project_tasks` and consults the wait index only for `next_check_at`. The file
is only a timing hint; it is not Task state, a quota observation, permission to resume, or dispatch
authority.

Reconciliation discovers Tasks from `TaskStore.list_project_tasks` and consults the wait index only
for `next_check_at`. A due-page read never changes TaskStore or wait files and never calls a
provider, workspace, or adapter. Existing spending and execution gates remain authoritative.

## Bounded page contract

- One call examines exactly one TaskStore page. It uses the ProductRunner's configured Project,
  the supplied `TaskPageCursor | None`, and a strict `page_size` from 1 through 128. It does not
  enumerate the wait directory or loop over subsequent TaskStore pages.
- `now` must be timezone-aware; reject a naive or non-datetime value before reading a page.
- The result contains up to `page_size` due `TaskKey` values and the TaskStore page's
  `next_cursor`. Due keys retain the TaskStore order `(created_at_us, task_id)`, including when
  the due-key tuple is empty but a next cursor exists.
- A Task is a due candidate only when its validated current head belongs to this Project, has
  `runner_kind == "PRODUCT"`, and has state `WAITING_FOR_QUOTA`.
- For each such Task, first read its Project-qualified record. If absent, a legacy flat record may
  be used only when its decoded `project_id` and `task_id` both match the requested TaskKey. After
  both locations are considered, a missing, unreadable, malformed, or identity-mismatched record
  counts as due now. A valid matching record is due when `now >= next_check_at`; an earlier reset
  hint is never proof of quota availability. Non-waiting, non-Product, and other-Project Tasks are
  never returned, regardless of stale files.
- A separate Project/Task-scoped observation-retry record takes precedence over normal wait timing.
  A valid future retry time defers discovery even if the normal wait record is missing or expired.
  A due retry permits fresh observation; it does not itself permit dispatch. A missing retry record
  falls back to normal wait due rules. An unreadable or malformed retry record fails closed and
  cannot silently reset back-off.
- TaskStore page errors fail closed: no result or cursor is returned and no owner progress is
  committed. A retry uses the same input cursor. A wait-file read error follows the missing-file
  rule and cannot alter Task state.

The page-size bound limits the number of Task records and index files examined by one call. It
does not promise a wall-clock or byte bound for validating each Task's complete receipt chain.

## Cursor and restart behavior

The cursor is traversal state only. The owner may retain it in memory while visiting one complete
Project pass; after `next_cursor` becomes `None`, the next pass starts at `after=None`. Process
restart also starts at `None`; no durable scan cursor is required or trusted as a recovery
position. Do not claim a Project-wide snapshot: each page is internally consistent, but pages are
separate TaskStore read transactions. A Task inserted or changed behind the current cursor may be
missed in that pass and must be discovered on a later pass from the beginning. A failure reading a
page must not advance past it.

## Composite identity and wait files

Task identity is `(project_id, task_id)`. TaskStore permits the same Task ID in different
Projects, and `state_root` is not proven to be Project-exclusive. The wait index therefore must
use a Project-qualified namespace, for example
`<state_root>/runner-quota-waits/projects/<project_id>/<task_id>.json`, with each component
validated as an `OpaqueId`. The reserved `projects` directory prevents a valid Project id from
colliding with a legacy flat filename. Every decoded record must match both expected IDs. A
record for the same Task ID in a different Project is a miss and cannot be read, overwritten, or
removed by this Project's registry. Runner lock paths used by a due visit must protect the same
composite Task identity.

The existing flat `<state_root>/runner-quota-waits/<task_id>.json` layout is legacy input only. A
matching legacy record is read without mutation and preserves its check time. New writes always
use the Project-qualified path; after that write succeeds, removal of a legacy file is allowed
only when its decoded Project/Task identity matches. Removing a wait likewise removes only a
matching legacy entry. A malformed or other-Project legacy file is never overwritten or removed.
If no valid matching entry exists, the Task is due now. This can cause an earlier fresh runner
visit after an index loss or an ambiguous legacy entry. The visit must still recheck current Task
state and wait timing under the Task lock, and all independent Spending Guard and execution
permissions still apply. This protocol grants no live execution authorization.

The offline observer-retry implementation was independently reviewed and accepted on 2026-11-08.
Observation failures have a different meaning from confirmed exhaustion and must not be written as
`QuotaWait` evidence. For a Task already in `WAITING_FOR_QUOTA`, each failed fresh observation
atomically increments a positive failure count and records `failed_at` and a bounded `next_retry_at`
under `runner-quota-observation-retries/projects/<project_id>/<task_id>.json`. The back-off uses the
quota back-off base and cap and survives runner restart. A failed observation for another Task
state creates no retry record. On a later successful observation that still finds all eligible
profiles exhausted, ProductRunner writes the normal quota wait and clears the observation retry.
When the Task leaves `WAITING_FOR_QUOTA`, its retry record is removed. The retry directory is an
existing-only Product Runtime resource and is included in opened directory pins and the fixed
generation digest. This does not establish owner-driven resume or profile switching.

## Due-task revalidation and state changes

A page is advisory because a Task or wait record can change after it is read. The caller must not
pass a cached candidate directly to generic `run()` as proof that a wait is due. ProductRunner
must provide a due-visit operation which, under the same Project/Task lock used by state-changing
runner calls:

1. Re-reads the current Task head and confirms the exact Project/Task identity, `PRODUCT` runner
   kind, and `WAITING_FOR_QUOTA` state.
2. Resolves the wait entry with the same Project-qualified-first, identity-checked legacy fallback
   used by page discovery, then evaluates it against a fresh aware current time. A future matching
   legacy-only record must defer the visit just like a future Project-qualified record; a missing,
   malformed, unreadable, or identity-mismatched record is due now.
3. Reads the separate retry record. A valid future `next_retry_at` defers the visit; a due retry
   invokes `_run_locked` for fresh observation, and no retry record leaves the normal wait due rule
   in effect. A malformed or unreadable retry record blocks the visit.
4. Returns without provider activity when the Task is no longer waiting or the applicable schedule
   is not due; otherwise advances the Task through the existing `_run_locked` path.

This revalidation is separate from `run()`: an explicit `run()` call remains an explicit resume
and is not blocked by the scheduling hint. Reconciliation does not rewrite or remove index files;
the existing runner transitions continue to record before entering the wait and remove after
leaving it. Stale files for non-waiting Tasks are ignored; garbage collection is outside this
protocol.

The due visit holds the Task lock through any started/offloaded work and cancellation drain,
matching existing ProductRunner behavior. A TaskStore failure, identity mismatch, lock conflict,
or uncertainty about current state must not dispatch from the stale page candidate.

## Acceptance criteria

The implementation and focused evidence must establish:

- strict page-size and cursor validation, one TaskStore page per call, including empty due pages
  with a continuation cursor, and rejection of naive `now` before page access;
- missing, unreadable, malformed, wrong-Project, future, and exactly-due wait records;
- only current Product Tasks in `WAITING_FOR_QUOTA` are returned, and scanning performs no writes
  or provider/adapter calls;
- the same Task ID in two Projects has isolated wait records and due-visit locks under a shared
  `state_root`; a valid legacy record preserves its hint, while a wrong-Project legacy record is
  neither read as authority nor overwritten or removed;
- a stale page candidate that becomes non-waiting or not-yet-due is skipped after locked
  revalidation, including when the only valid future hint is in a matching legacy record, while
  an explicit `run()` remains unaffected;
- interruption/restart begins a complete scan at `after=None`; an item inserted behind a cursor
  is observed on a later full pass; no cross-page snapshot is claimed;
- TaskStore read failure does not advance a cursor or authorize a due visit; wait-file read
  failure follows the due-now recovery rule;
- provider quota observer errors remain distinguishable from a confirmed quota block and cannot
  be silently converted into an automatic quota wait; validate this separately in owner
  acceptance before claiming reliable automatic account switching and resumption;
- bounded owner integration, scheduler fairness, dispatch limits, and restart behavior are tested
  separately before any Runtime owner acceptance; the end-to-end owner must continue without an
  open chat connection, switch eligible accounts on quota exhaustion, and resume quota waits
  automatically without a user resume action.

No full-M2 or M3 acceptance follows from this protocol. M2 remains gated on its other independent
acceptance requirements.
