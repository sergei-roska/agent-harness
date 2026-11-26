# Product UI implementation handoff

The [owner's dashboard](../../artifacts/dashboard) is the source for the
Product rebuild. Read the [screen passes](README.md) before replacing a view.
The first release supports Codex and the approved Developer and Reviewer/Tester
Roles. The fixture mode remains available for offline checks.

## Delivery order

1. **Application shell and Status Board.** Reuse the package-owned entry point
   in `src/agent_harness/control_plane/web`, the existing Project selection
   and navigation, and the dark/light theme preference. Adapt the prototype's
   layout and verify keyboard navigation and focus, responsive sidebar, history,
   and both themes. Render one bounded page from the existing Task list with
   explicit loading, error, empty and page states. Route cards to the existing
   exact Task detail and retain the read-only Runtime status. Apply the agreed
   status groups. Do not create interactive drops that imply a Task can be moved
   to an arbitrary Runtime state.
2. **Board data and Task workflow.** Decide card title, Role attribution and
   model evidence before extending the list summary. Keep the response bounded
   and preserve project-scoped cursor behavior. Use the summary for cards,
   search and visible counts. Do not issue an exact-detail request per card.
   Use the agreed Ticket form and detail layout over the existing submit,
   cancel, resume, verified artifact, review-report and review endpoints.
   Preserve exact-request retries, the scope of the selected Project, and the
   distinction between queued requests and verified outcomes. Treat Backlog
   drafts and Task edit, priority, incoming attachments, and external links as
   separate gaps if retained.
3. **Connections and remaining screens.** Reuse the existing Codex profile
   operations, including disabled creation, terminal login guidance, explicit
   verification and observed quota. Implement Pipelines, Monitor, Decisions,
   Docs and Battle Pass only after their agreed data sources and release scope
   are clear. Keep shipped controls truthful while the corresponding backend
   is unavailable.

Check each integrated slice at `http://127.0.0.1:8000/ui/` through
`./launcher.sh`, or use a separate port while the existing launcher is in use.
For real Product reads use the documented
[existing-root launcher arguments](../../README.md#setup-running-and-verification).
Use a disposable offline Product root for state-changing browser checks.
Record desktop and narrow layouts in both themes, keyboard focus and dialog
dismissal, Project and Task navigation, and loading, empty, error and wait
states. Use the existing Product API tests for any changed contract.

## Implemented Status Board

The Product shell has Board, Runtime and Connections tabs. Board is the
default Product page. It keeps the `#tasks` route and groups the current page of up to 32 Task records:

| Column | Recorded Task states |
| --- | --- |
| Pending | `PENDING`, `WAITING_FOR_QUOTA` |
| In Progress | `RUNNING` |
| Needs Attention | `WAITING_FOR_APPROVAL`, `RECOVERING` |
| Closed | `COMPLETED`, `FAILED`, `CANCELLED` |

Unrecognized states appear under Other states. The cards show Task ID, state
and update time. The list deliberately excludes the private Task goal.
New Ticket opens the existing queue form. A durable request receipt stays in
view even before a Task record appears. The project-scoped Task detail retains
the existing cancellation, resume and review controls. The first slice uses
these operations with no mutable Backlog, arbitrary drops, or fabricated Role
and model values.

## Implemented Task detail

New Board and Task detail links carry the Project in the fragment, including
when returning to the original Task from a saved request. Browser history
restores that Project. An unavailable or invalid scope displays an error
without reading a Task or Board from a different Project. Existing links
without a Project continue to open in the selected Project.

Task details retain their existing route. The header reports the Task state,
Project, and Task reference. Section controls lead to the overview, recorded
execution, results and review, and Task requests. An approval-waiting Task gives the results and
review control prominence. The page uses the existing goal, criteria, Run,
verified downloads, review report and decision, cancellation, and resume
flows. Task actions remain explicitly scoped to the selected Task.

Recorded execution uses the current Run bundle already read for Task detail.
It shows up to 32 Steps in recorded order and up to 8 Attempts per Step.
It identifies assigned profiles and providers, exact outcomes and observed
timestamps. Task state stays independent, including while completed work
awaits review. The Board does not fetch Run details for its cards.

## Implemented Connections

The Connections tab uses the existing Codex profile routes. Its cards show
recorded credential and catalog state, shared account-bucket facts, and quota
source and freshness. A stale observation is marked as historical. Add profile
creates a disabled profile and leaves login to the terminal. Refresh only reads
local records. Check login remains an explicit non-turn action, and credit use
can only be turned off.

## Remaining decisions

Each reference is an ID in the linked screen pass. These questions apply when
the corresponding features enter scope.

| Area | Decision | Screen questions |
| --- | --- | --- |
| Additional Task transitions | Should the Product expose additional explicit operator transitions or editable initial state? | [Shell](app-shell.md) S3, [Board](tab-board.md) B1, [Ticket create](modal-ticket-create.md) U2 |
| Board titles and Backlog | Should Tasks have a separate display title and should the Product support separately editable Backlog drafts? | [Shell](app-shell.md) S5, [Board](tab-board.md) B2 and B5, [Ticket create](modal-ticket-create.md) U1, [Ticket detail](modal-ticket-detail.md) U5 |
| Roles and model badges | Which Roles appear, and does a ticket group by assigned Role or current executing Role? What does toggling a Role change? What should the model badge show before an actual invocation? | [Shell](app-shell.md) S1, S3 and S4, [Board](tab-board.md) B3 and B4 |
| Shell status | What does the green dot beside the operator name represent? | [Shell](app-shell.md) S2 |
| Pause and stop | What Task state should Pause or Stop leave, and what execution does Resume continue? | [Ticket detail](modal-ticket-detail.md) U1 and U2 |
| Task references and history | Do bare Jira keys become links? Do Role Runs count distinct Roles or invocations? Do Turns show recorded actions and observations alone or include displayable provider summaries? | [Ticket detail](modal-ticket-detail.md) U3, U4 and U6 |
| Connections | Which non-Codex provider templates and per-Role routing controls belong in future Product scope? | [Connections](tab-connections.md) P1, [Provider modal](modal-provider-create.md) P1 |
| Pipelines | Does a pipeline card represent a configured workflow, a Run, or another product entity? | [Pipelines](tab-pipelines.md) P1 |
| Monitor | Does Clear reset the visible log view or remove retained history? | [Monitor](tab-monitor.md) M1 |
| Decisions and escalation | Which records qualify as ADRs, and which escalation types should have real approvals? | [Decisions](tab-decisions.md) D1 and D2, [Approval](modal-approval.md) U1 |
| Docs | Which documents and sources should the viewer expose? | [Docs](tab-docs.md) DOC1 |
| Battle Pass | Is it a static Easter egg or real progression with rewards and purchases? | [Shell](app-shell.md) S6, [Battle Pass](modal-battlepass.md) B1 |
