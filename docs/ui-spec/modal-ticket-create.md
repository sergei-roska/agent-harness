# Screen pass: `modals/ticket-create.html`

## Inventory

| # | Control (`id` / selector) | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `btn-browse-attachments` | `artifacts/dashboard/modals/ticket-create.html:85` | `artifacts/dashboard/js/modals/ticket-modal.js:612` |
| 2 | `btn-submit-ticket` | `artifacts/dashboard/modals/ticket-create.html:94` | `artifacts/dashboard/js/modals/ticket-modal.js:425`, `artifacts/dashboard/js/modals/ticket-modal.js:462`, `artifacts/dashboard/js/modals/ticket-modal.js:614` |
| 3 | `btn-ticket-form-view-details` | `artifacts/dashboard/modals/ticket-create.html:91` | `artifacts/dashboard/js/modals/ticket-modal.js:426`, `artifacts/dashboard/js/modals/ticket-modal.js:463`, `artifacts/dashboard/js/modals/ticket-modal.js:617` |
| 4 | `form-add-ticket` | `artifacts/dashboard/modals/ticket-create.html:8` | `artifacts/dashboard/js/modals/ticket-modal.js:422`, `artifacts/dashboard/js/modals/ticket-modal.js:615` |
| 5 | `modal-add-ticket` | `artifacts/dashboard/modals/ticket-create.html:2` | `artifacts/dashboard/js/modals/ticket-modal.js:421`, `artifacts/dashboard/js/modals/ticket-modal.js:459`, `artifacts/dashboard/js/modals/ticket-modal.js:641`, `artifacts/dashboard/js/modals/ticket-modal.js:727` |
| 6 | `modal-ticket-form-title` | `artifacts/dashboard/modals/ticket-create.html:5` | `artifacts/dashboard/js/modals/ticket-modal.js:423`, `artifacts/dashboard/js/modals/ticket-modal.js:460` |
| 7 | `ticket-ac-input` | `artifacts/dashboard/modals/ticket-create.html:44` | `artifacts/dashboard/js/modals/ticket-modal.js:470`, `artifacts/dashboard/js/modals/ticket-modal.js:663` |
| 8 | `ticket-attachments-input` | `artifacts/dashboard/modals/ticket-create.html:84` | `artifacts/dashboard/js/modals/ticket-modal.js:610` |
| 9 | `ticket-attachments-preview` | `artifacts/dashboard/modals/ticket-create.html:86` | `artifacts/dashboard/js/modals/ticket-modal.js:427`, `artifacts/dashboard/js/modals/ticket-modal.js:464`, `artifacts/dashboard/js/modals/ticket-modal.js:611` |
| 10 | `ticket-confluence` | `artifacts/dashboard/modals/ticket-create.html:72` | `artifacts/dashboard/js/modals/ticket-modal.js:474`, `artifacts/dashboard/js/modals/ticket-modal.js:666` |
| 11 | `ticket-desc-input` | `artifacts/dashboard/modals/ticket-create.html:39` | `artifacts/dashboard/js/modals/ticket-modal.js:469`, `artifacts/dashboard/js/modals/ticket-modal.js:662` |
| 12 | `ticket-edit-id` | `artifacts/dashboard/modals/ticket-create.html:9` | `artifacts/dashboard/js/modals/ticket-modal.js:424`, `artifacts/dashboard/js/modals/ticket-modal.js:461`, `artifacts/dashboard/js/modals/ticket-modal.js:656` |
| 13 | `ticket-figma` | `artifacts/dashboard/modals/ticket-create.html:76` | `artifacts/dashboard/js/modals/ticket-modal.js:475`, `artifacts/dashboard/js/modals/ticket-modal.js:667` |
| 14 | `ticket-jira-issue` | `artifacts/dashboard/modals/ticket-create.html:59` | `artifacts/dashboard/js/modals/ticket-modal.js:472`, `artifacts/dashboard/js/modals/ticket-modal.js:664` |
| 15 | `ticket-jira-parents` | `artifacts/dashboard/modals/ticket-create.html:68` | `artifacts/dashboard/js/modals/ticket-modal.js:473`, `artifacts/dashboard/js/modals/ticket-modal.js:665` |
| 16 | `ticket-priority` | `artifacts/dashboard/modals/ticket-create.html:50` | `artifacts/dashboard/js/modals/ticket-modal.js:444`, `artifacts/dashboard/js/modals/ticket-modal.js:471`, `artifacts/dashboard/js/modals/ticket-modal.js:661` |
| 17 | `ticket-role` | `artifacts/dashboard/modals/ticket-create.html:14` | `artifacts/dashboard/js/modals/ticket-modal.js:438`, `artifacts/dashboard/js/modals/ticket-modal.js:466`, `artifacts/dashboard/js/modals/ticket-modal.js:660` |
| 18 | `ticket-status-input` | `artifacts/dashboard/modals/ticket-create.html:19` | `artifacts/dashboard/js/modals/ticket-modal.js:441`, `artifacts/dashboard/js/modals/ticket-modal.js:467`, `artifacts/dashboard/js/modals/ticket-modal.js:659` |
| 19 | `ticket-title-input` | `artifacts/dashboard/modals/ticket-create.html:34` | `artifacts/dashboard/js/modals/ticket-modal.js:468`, `artifacts/dashboard/js/modals/ticket-modal.js:616` |

Controls in this screen: **19**. Of those, never touched by a script: **0**. The form container is handled through a listener. `artifacts/dashboard/js/modals/ticket-modal.js:653`

## Extraction

| Control | Trigger | Mockup behaviour (`file:line`) | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `btn-browse-attachments` | Click | Opens the hidden file picker. `artifacts/dashboard/js/modals/ticket-modal.js:619` | Open a local picker; gap: input attachment upload. | |
| `btn-submit-ticket` | Input / submit | Starts disabled on create, enabled by nonblank trimmed title; edit starts enabled. Submits the form. `artifacts/dashboard/js/modals/ticket-modal.js:432`, `artifacts/dashboard/js/modals/ticket-modal.js:479`, `artifacts/dashboard/js/modals/ticket-modal.js:647` | Use native required validation and map to supported submission; gap: edit and additional fields. | |
| `btn-ticket-form-view-details` | Click | Hidden on create; edit shows it and closes form then opens detail without saving. `artifacts/dashboard/js/modals/ticket-modal.js:436`, `artifacts/dashboard/js/modals/ticket-modal.js:483`, `artifacts/dashboard/js/modals/ticket-modal.js:638` | Switch locally; do not silently save. | |
| `form-add-ticket` | Submit | Prevents default, trims fields; edit mutates matching in-memory ticket and appends a status or update log; create generates random TICKET ID, timestamp, empty attempts/turns and log, unshifts state, closes and redraws. `artifacts/dashboard/js/modals/ticket-modal.js:653`, `artifacts/dashboard/js/modals/ticket-modal.js:680`, `artifacts/dashboard/js/modals/ticket-modal.js:704`, `artifacts/dashboard/js/modals/ticket-modal.js:727` | POST Product Task with supported required fields; gap: persisted edit, arbitrary initial state and extra metadata. See U1. | |
| `modal-add-ticket` | Open | Create resets form and defaults; edit requires matching in-memory ticket and prepopulates; both open. `artifacts/dashboard/js/modals/ticket-modal.js:417`, `artifacts/dashboard/js/modals/ticket-modal.js:452` | Open create or selected Task editor; gap: persisted editing. | |
| `modal-ticket-form-title` | Open | Shows Create Ticket or Edit Ticket / Edit Backlog Ticket with ID. `artifacts/dashboard/js/modals/ticket-modal.js:431`, `artifacts/dashboard/js/modals/ticket-modal.js:478` | Render mode and identity locally. | |
| `ticket-ac-input` | Input / submit | Optional multiline text, prefilled on edit, trimmed and stored unchanged. `artifacts/dashboard/modals/ticket-create.html:42`, `artifacts/dashboard/js/modals/ticket-modal.js:489`, `artifacts/dashboard/js/modals/ticket-modal.js:674` | Product submission requires a nonempty list of nonblank criteria; gap: conversion from multiline text. | |
| `ticket-attachments-input` | Change | Multiple accepted image/document files; only unique filenames are kept in memory, no bytes. `artifacts/dashboard/modals/ticket-create.html:84`, `artifacts/dashboard/js/modals/ticket-modal.js:621` | gap: new input attachment upload and persistence. | |
| `ticket-attachments-preview` | Change / edit | Renders escaped filename chips or No files attached. `artifacts/dashboard/js/modals/ticket-modal.js:6`, `artifacts/dashboard/js/modals/ticket-modal.js:447`, `artifacts/dashboard/js/modals/ticket-modal.js:496` | gap: persisted input attachment metadata. | |
| `ticket-confluence` | Input / submit | Optional multiline reference text, prefilled and trimmed. `artifacts/dashboard/modals/ticket-create.html:71`, `artifacts/dashboard/js/modals/ticket-modal.js:493`, `artifacts/dashboard/js/modals/ticket-modal.js:677` | gap: Task reference metadata. | |
| `ticket-desc-input` | Input / submit | Optional description, prefilled and trimmed. `artifacts/dashboard/modals/ticket-create.html:38`, `artifacts/dashboard/js/modals/ticket-modal.js:488`, `artifacts/dashboard/js/modals/ticket-modal.js:673` | Product has required goal; separate description gap, see U1. | |
| `ticket-edit-id` | Open / submit | Hidden ID empty for create, filled from ticket for edit and chooses mutation branch on submit. `artifacts/dashboard/js/modals/ticket-modal.js:430`, `artifacts/dashboard/js/modals/ticket-modal.js:477`, `artifacts/dashboard/js/modals/ticket-modal.js:656` | Use selected project and Task identity; gap: edit API. | |
| `ticket-figma` | Input / submit | Optional multiline reference text, prefilled and trimmed. `artifacts/dashboard/modals/ticket-create.html:75`, `artifacts/dashboard/js/modals/ticket-modal.js:494`, `artifacts/dashboard/js/modals/ticket-modal.js:678` | gap: Task reference metadata. | |
| `ticket-jira-issue` | Input / submit | Optional issue key or URL, prefilled with legacy Jira fallback and trimmed. `artifacts/dashboard/modals/ticket-create.html:58`, `artifacts/dashboard/js/modals/ticket-modal.js:491`, `artifacts/dashboard/js/modals/ticket-modal.js:675` | gap: Task reference metadata. | |
| `ticket-jira-parents` | Input / submit | Optional multiple parent keys or URLs as text, prefilled and trimmed. `artifacts/dashboard/modals/ticket-create.html:64`, `artifacts/dashboard/js/modals/ticket-modal.js:492`, `artifacts/dashboard/js/modals/ticket-modal.js:676` | gap: Task reference metadata. | |
| `ticket-priority` | Change / submit | Normal, High or Low; defaults Normal; edit prefilled and value stored. `artifacts/dashboard/modals/ticket-create.html:49`, `artifacts/dashboard/js/modals/ticket-modal.js:444`, `artifacts/dashboard/js/modals/ticket-modal.js:490`, `artifacts/dashboard/js/modals/ticket-modal.js:671` | gap: Task priority. | |
| `ticket-role` | Change / submit | Required select populated from fixture Roles; defaults developer; edit prefilled; selection stored. `artifacts/dashboard/modals/ticket-create.html:13`, `artifacts/dashboard/js/app.js:5`, `artifacts/dashboard/js/modals/ticket-modal.js:438`, `artifacts/dashboard/js/modals/ticket-modal.js:485`, `artifacts/dashboard/js/modals/ticket-modal.js:670` | gap: selectable per-Task Role assignment in Product submission; fixture Roles are not approved product Roles. | |
| `ticket-status-input` | Change / submit | Required select offers backlog, pending, in progress, paused, waiting human, blocked, done, cancelled; defaults backlog, edit prefilled and selected state stored without transition validation. `artifacts/dashboard/modals/ticket-create.html:18`, `artifacts/dashboard/js/modals/ticket-modal.js:441`, `artifacts/dashboard/js/modals/ticket-modal.js:486`, `artifacts/dashboard/js/modals/ticket-modal.js:669` | gap: editable initial status and transitions; Product submission is not arbitrary state mutation. | |
| `ticket-title-input` | Input / submit | Required title enables submit when trimmed nonblank; prefilled on edit and trimmed on submit. `artifacts/dashboard/modals/ticket-create.html:33`, `artifacts/dashboard/js/modals/ticket-modal.js:487`, `artifacts/dashboard/js/modals/ticket-modal.js:647`, `artifacts/dashboard/js/modals/ticket-modal.js:672` | Product requires goal; separate title gap, see U1. | |
| `[data-close="modal-add-ticket"]` | Click | Header X and Cancel close via shared handler; edits are not saved. `artifacts/dashboard/modals/ticket-create.html:6`, `artifacts/dashboard/modals/ticket-create.html:93`, `artifacts/dashboard/js/app.js:15` | Close locally. | |
| `.btn-remove-attachment` | Click | Generated per chip, stops propagation, removes that index from in-memory filenames and redraws. `artifacts/dashboard/js/modals/ticket-modal.js:13`, `artifacts/dashboard/js/modals/ticket-modal.js:20` | gap: input attachment removal. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Title, description, criteria | strings / multiline | `artifacts/dashboard/modals/ticket-create.html:32`, `artifacts/dashboard/modals/ticket-create.html:42` | Partial: Product submission requires goal and nonempty criteria list (`src/agent_harness/control_plane/product_api.py:290`). |
| Role, state, priority, references and filenames | select values and strings | `artifacts/dashboard/modals/ticket-create.html:13`, `artifacts/dashboard/modals/ticket-create.html:49`, `artifacts/dashboard/modals/ticket-create.html:63`, `artifacts/dashboard/modals/ticket-create.html:84` | No corresponding arbitrary Task authoring fields in Product submission. |
| Submission identity and additional required inputs | IDs and structured values | The prototype generates ID and omits Product inputs. `artifacts/dashboard/js/modals/ticket-modal.js:706` | Product submission schema requires additional fields (`src/agent_harness/control_plane/product_api.py:290`). |

## Simulation boundary

- [ ] Create and edit operate only on fixture memory; random ID and timestamps are fabricated. `artifacts/dashboard/js/modals/ticket-modal.js:680`, `artifacts/dashboard/js/modals/ticket-modal.js:704`
- [ ] Attachments retain filenames only, not file contents. `artifacts/dashboard/js/modals/ticket-modal.js:621`
- [ ] Role choices are fixture data, not an approved Role catalog. `artifacts/dashboard/js/app.js:5`, `artifacts/dashboard/js/state.js:1`

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| U1 | How do separate title and description map to the Product Task goal? | Submission and edit mapping. |
| U2 | What should arbitrary status selection mean for creation and editing? | Task lifecycle controls. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "ticket-create.html" --list
```

- [ ] Gate green for this screen
- [ ] Every control in the inventory appears exactly once in the extraction table
- [ ] Every mockup behaviour has a source citation
- [ ] Every simulation is listed
- [ ] No acceptance checkbox is pre-ticked
