# Product UI specification from the owner's prototype

Status: in progress (2026-11-26). The owner's prototype in
[`artifacts/dashboard`](../../artifacts/dashboard) replaces the current Product UI as the
requirement for the Product interface. Open it with any static file server
(`python3 -m http.server --directory artifacts/dashboard 8732`, then `/index.html`).

## The one rule

A claim about behaviour is admissible only with a `file:line` citation into
`artifacts/dashboard`. A citation to a document about the prototype is not admissible.

## Procedure

- One file per screen in this directory: `app-shell.md` for the frame in `index.html` and
  `js/layout/*` (sidebar, header tabs, theme, global buttons), then one file per fragment named
  after it, for example `tab-board.md` for `tabs/board.html` with `js/tabs/board.js`, and
  `modal-ticket-detail.md` for `modals/ticket-detail.html` with `js/modals/ticket-modal.js`.
- Fill [TEMPLATE.md](TEMPLATE.md) for exactly one screen at a time. Every control id of the
  screen in [`../ui-spec-inventory.json`](../ui-spec-inventory.json) appears exactly once in its
  extraction table, written verbatim (the gate matches ids verbatim). Ids that `js` builds at
  run time (for example `cards-${status}`) are listed with their concrete values.
- "Mockup behaviour" quotes what the handler does, including fakes (`setTimeout`, canned
  data in `js/state.js`, in-memory pushes, `alert`), with `file:line`. `no handler` is a valid
  answer.
- "Required real behaviour" names the existing backend that serves it, or says
  `gap: <what is missing>`. Existing Product API routes (prefix `/api/v1/product`):
  `GET /projects`; `GET|POST /projects/{project_id}/tasks`; `GET /projects/{project_id}/tasks/{task_id}`;
  `GET .../tasks/{task_id}/artifacts/{artifact_id}`; `GET .../tasks/{task_id}/review-report`;
  `POST .../tasks/{task_id}/review|cancel|resume`; `GET /runtime/status`;
  `GET /codex/profiles`; `POST /codex/profiles/{profile_id}/observe|verify|login|enable|disable|credit-use`.
  Everything else (Project creation, Roles and Agents, snapshots, owner START/STOP,
  other providers) exists only as operator CLI commands (see [LOCAL_OPERATOR](../LOCAL_OPERATOR.md))
  or not at all, and is a `gap`.
- The current release scope is one provider (Codex) and the Roles Developer and
  Reviewer/Tester (README, roadmap paragraph). Do not decide scope in the spec: describe what
  the prototype requires and mark the backend status; scope forks go to "Undecided".
- Gate: the pinned check `ui-spec-coverage` lists every control id no spec file mentions yet.

## Screen order

1. `app-shell.md` (frame, sidebar roles, header tabs, theme, Battle Pass button, New Ticket button)
2. `tab-board.md`, 3. `modal-ticket-detail.md`, 4. `modal-ticket-create.md`, 5. `modal-approval.md`,
6. `tab-connections.md`, 7. `modal-provider-create.md`, 8. `tab-pipelines.md`, 9. `tab-monitor.md`,
10. `tab-decisions.md`, 11. `tab-docs.md`, 12. `modal-battlepass.md`
