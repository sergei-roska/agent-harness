# Screen pass: `modals/approval.html`

## Inventory

| # | Control (`id` / selector) | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `m3-category-badge` | `artifacts/dashboard/modals/approval.html:7` | `artifacts/dashboard/js/modals/approval.js:10` |
| 2 | `m3-dynamic-body` | `artifacts/dashboard/modals/approval.html:11` | `artifacts/dashboard/js/modals/approval.js:11` |
| 3 | `m3-dynamic-footer` | `artifacts/dashboard/modals/approval.html:14` | `artifacts/dashboard/js/modals/approval.js:12` |
| 4 | `m3-modal-title` | `artifacts/dashboard/modals/approval.html:6` | `artifacts/dashboard/js/modals/approval.js:9` |
| 5 | `modal-approval` | `artifacts/dashboard/modals/approval.html:2` | `artifacts/dashboard/js/modals/approval.js:13`, `artifacts/dashboard/js/modals/approval.js:496`, `artifacts/dashboard/js/modals/approval.js:587` |

Controls in this screen: **5**. Of those, never touched by a script: **0**. The dynamic body/footer are populated through references. `artifacts/dashboard/js/modals/approval.js:30`

Generated IDs and selectors below belong to this screen even when the scanner assigns them to `<app shell>` or misses them. Cards use selected styling from `artifacts/dashboard/css/tabs/decisions.css:229`, `artifacts/dashboard/css/tabs/decisions.css:247`.

## Extraction

| Control | Trigger | Mockup behaviour (`file:line`) | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `modal-approval` | Open / close | Escalation card opens only if ID matches state; close removes open class without resolving. `artifacts/dashboard/js/tabs/decisions.js:136`, `artifacts/dashboard/js/modals/approval.js:4`, `artifacts/dashboard/js/modals/approval.js:585` | gap: escalation list and resolution API. | |
| `m3-modal-title` | Open | Sets type-specific title and accent, with generic fallback. `artifacts/dashboard/js/modals/approval.js:15`, `artifacts/dashboard/js/modals/approval.js:20`, `artifacts/dashboard/js/modals/approval.js:45` | gap: escalation type and presentation. | |
| `m3-category-badge` | Open | Shows configured icon, class and category label with generic fallback. `artifacts/dashboard/js/modals/approval.js:16`, `artifacts/dashboard/js/modals/approval.js:25` | gap: escalation category data. | |
| `m3-dynamic-body` | Open | Builds type-specific body with Role, ticket ID, escalation ID and urgency; renders fixture reason and type data. `artifacts/dashboard/js/modals/approval.js:30`, `artifacts/dashboard/js/modals/approval.js:66`, `artifacts/dashboard/js/state.js:423` | gap: escalation detail data. | |
| `m3-dynamic-footer` | Open | Renders type-specific pair of actions, or generic Deny/Approve. `artifacts/dashboard/js/modals/approval.js:34`, `artifacts/dashboard/js/modals/approval.js:390` | gap: type-specific escalation actions. | |
| `[data-close="modal-approval"]` | Click | X removes open class; no decision recorded. `artifacts/dashboard/modals/approval.html:9`, `artifacts/dashboard/js/modals/approval.js:585` | Close locally. | |
| `m3-command-payload` | Display | Displays fixture command. `artifacts/dashboard/js/modals/approval.js:88` | gap: command authorization request payload. | |
| `btn-copy-command` | Click | If clipboard exists, writes command text, shows Copied! and restores label after 1500ms; no error handling. `artifacts/dashboard/js/modals/approval.js:447` | Copy displayed command locally. | |
| `m3-cmd-env` | Change / confirm | Staging, pre-prod, production; staging selected only when fixture matches; confirmation reads value with targetEnv/staging fallback into log. `artifacts/dashboard/js/modals/approval.js:98`, `artifacts/dashboard/js/modals/approval.js:503` | gap: environment-specific authorization. | |
| `m3-cmd-timeout` | Change | 30s, 2m, 5m default, 15m; no handler or read on confirm. `artifacts/dashboard/js/modals/approval.js:105`, `artifacts/dashboard/js/modals/approval.js:495` | gap: command timeout semantics. | |
| `m3-opt-dryrun` | Change | Checked by default; no handler or read on confirm. `artifacts/dashboard/js/modals/approval.js:116`, `artifacts/dashboard/js/modals/approval.js:495` | gap: preflight verification semantics. | |
| `m3-opt-snapshot` | Change | Checked by default; no handler or read on confirm. `artifacts/dashboard/js/modals/approval.js:121`, `artifacts/dashboard/js/modals/approval.js:495` | gap: snapshot semantics. | |
| `m3-fork-options` | Display | Renders fixture option title, description, tags and selected marker. `artifacts/dashboard/js/modals/approval.js:128` | gap: decision options. | |
| `[data-opt-id]` | Click / confirm | Click selects one sibling; confirm uses selected option or first and logs title and notes. `artifacts/dashboard/js/modals/approval.js:139`, `artifacts/dashboard/js/modals/approval.js:435`, `artifacts/dashboard/js/modals/approval.js:507` | gap: decision recording. | |
| `m3-decision-notes` | Input / confirm | Optional text included in in-memory resolution log. `artifacts/dashboard/js/modals/approval.js:154`, `artifacts/dashboard/js/modals/approval.js:511` | gap: decision guidance storage. | |
| `m3-record-adr` | Change / confirm | Checked by default; if checked confirm pushes an ADR object to state.decisions; no file written. `artifacts/dashboard/js/modals/approval.js:159`, `artifacts/dashboard/js/modals/approval.js:514` | gap: decision persistence; label describes a file not written by prototype. | |
| `m3-q-q_grace` | Select | Generated select from fixture question options; no read at resolution. `artifacts/dashboard/js/state.js:483`, `artifacts/dashboard/js/modals/approval.js:173` | gap: structured clarification answers. | |
| `m3-radio-q_retention` | Select | Generated radio group; first option checked; no read at resolution. `artifacts/dashboard/js/state.js:496`, `artifacts/dashboard/js/modals/approval.js:184` | gap: structured clarification answers. | |
| `m3-chk-q_export` | Change | Generated checkbox initialized from fixture; no read at resolution. `artifacts/dashboard/js/state.js:506`, `artifacts/dashboard/js/modals/approval.js:198` | gap: structured clarification answers. | |
| `m3-pm-clarifications` | Input / confirm | Optional text enters in-memory resolution log; question answers are not read. `artifacts/dashboard/js/modals/approval.js:212`, `artifacts/dashboard/js/modals/approval.js:526` | gap: clarification submission. | |
| `m3-secret-value` | Input | Password input with autocomplete off; toggled visible but never read or injected. `artifacts/dashboard/js/modals/approval.js:237`, `artifacts/dashboard/js/modals/approval.js:461`, `artifacts/dashboard/js/modals/approval.js:530` | gap: supported secret provisioning boundary; do not infer storage or injection from prototype. | |
| `btn-toggle-secret-visibility` | Click | Switches secret input between password and text and swaps icon. `artifacts/dashboard/js/modals/approval.js:461` | Toggle local visibility. | |
| `m3-secret-scope` | Change / confirm | Radio defaults session, alternative env; selected value enters log but no secret is saved or injected. `artifacts/dashboard/js/modals/approval.js:245`, `artifacts/dashboard/js/modals/approval.js:530` | gap: authorized secret lifetime and storage mechanism. | |
| `m3-mask-logs` | Change | Checked by default; no handler or read. `artifacts/dashboard/js/modals/approval.js:259`, `artifacts/dashboard/js/modals/approval.js:530` | gap: actual secret masking enforcement. | |
| `m3-cb-strategies` | Display | Shows fixture failure reason, description, traceback and strategy cards. `artifacts/dashboard/js/modals/approval.js:265` | gap: failure evidence and resolution options. | |
| `[data-strat-id]` | Click / confirm | Selects sibling; confirm logs chosen strategy or first fallback; strat-abort marks blocked, others in_progress. `artifacts/dashboard/js/modals/approval.js:283`, `artifacts/dashboard/js/modals/approval.js:435`, `artifacts/dashboard/js/modals/approval.js:534` | gap: circuit resolution and task effect. | |
| `m3-cb-prompt` | Input / confirm | Optional guidance enters in-memory log. `artifacts/dashboard/js/modals/approval.js:296`, `artifacts/dashboard/js/modals/approval.js:538` | gap: correction prompt delivery. | |
| `m3-sec-duration` | Change / confirm | Options from fixture; confirm logs selected duration or 30 days. `artifacts/dashboard/js/modals/approval.js:320`, `artifacts/dashboard/js/modals/approval.js:545` | gap: exception duration enforcement. | |
| `m3-sec-justification` | Input / confirm | Prepopulated text read into log with fallback; label says required but no validation. `artifacts/dashboard/js/modals/approval.js:327`, `artifacts/dashboard/js/modals/approval.js:547` | gap: security exception authorization and validation. | |
| `m3-sec-ack` | Change | Checked by default; no handler or read. `artifacts/dashboard/js/modals/approval.js:332`, `artifacts/dashboard/js/modals/approval.js:545` | gap: acknowledgment semantics. | |
| `m3-scope-options` | Display | Shows original and revised fixture points/days and option cards; +3 days is literal. `artifacts/dashboard/js/modals/approval.js:338` | gap: scope baseline and options. | |
| `[data-scope-id]` | Click / confirm | Selects sibling; confirm logs chosen option or first fallback with notes. `artifacts/dashboard/js/modals/approval.js:359`, `artifacts/dashboard/js/modals/approval.js:435`, `artifacts/dashboard/js/modals/approval.js:550` | gap: scope governance decision. | |
| `m3-scope-notes` | Input / confirm | Optional notes enter in-memory log. `artifacts/dashboard/js/modals/approval.js:374`, `artifacts/dashboard/js/modals/approval.js:554` | gap: scope decision notes. | |
| `btn-escalation-confirm` | Click | Labels vary by category: execute, lock, submit answers, inject, resolve, whitelist or confirm scope. Handler only updates fixture state/log and removes escalation; no such external action occurs. `artifacts/dashboard/js/modals/approval.js:390`, `artifacts/dashboard/js/modals/approval.js:478`, `artifacts/dashboard/js/modals/approval.js:495`, `artifacts/dashboard/js/modals/approval.js:572` | gap: each distinct authorization action. Do not map these to Product result review. See U1. | |
| `btn-escalation-deny` | Click | Labels vary by category including research, backlog, mock, abort, patch and reject; all use same handler marking matching ticket blocked, logging denial, removing escalation and refreshing views. `artifacts/dashboard/js/modals/approval.js:390`, `artifacts/dashboard/js/modals/approval.js:486`, `artifacts/dashboard/js/modals/approval.js:563` | gap: category-specific denial outcomes; prototype labels do not implement them. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Escalation identity, category, Role, Task, urgency, reason and category-specific fields | Fixture objects and arrays | `artifacts/dashboard/js/state.js:423`, `artifacts/dashboard/js/modals/approval.js:66` | No Product escalation read or resolution contract. |
| Result review decision and exact result identity | Decision enum, artifact ID and SHA-256 | Not an escalation category in the prototype. `artifacts/dashboard/js/modals/approval.js:45` | Yes, separately: `src/agent_harness/control_plane/product_api.py:389`. |

Product `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/review` takes `APPROVED` or `REJECTED` and exact `result_artifact_id` and `result_artifact_sha256`, records the local operator decision, verifies closure, and returns Task `COMPLETED` or `FAILED`; changed or ineligible results return conflict. It never dispatches. `src/agent_harness/control_plane/product_api.py:389`, `src/agent_harness/control_plane/product_api.py:1163`, `src/agent_harness/control_plane/product_api.py:1188`, `src/agent_harness/control_plane/product_api.py:2058`. This is distinct from the seven prototype authorization categories.

## Simulation boundary

- [ ] All requests, metadata, strategy options, questions and outcomes originate in fixture memory. `artifacts/dashboard/js/state.js:423`, `artifacts/dashboard/js/modals/approval.js:4`
- [ ] Confirm and deny only mutate in-memory ticket status/log, optional in-memory ADR and escalation list, then redraw; no command, agent resume, secret injection, whitelist or scope operation is performed. `artifacts/dashboard/js/modals/approval.js:495`, `artifacts/dashboard/js/modals/approval.js:514`, `artifacts/dashboard/js/modals/approval.js:563`, `artifacts/dashboard/js/modals/approval.js:572`
- [ ] Timeout, dry-run, snapshot, structured answers, secret value, masking and security acknowledgment are not consumed by resolution. `artifacts/dashboard/js/modals/approval.js:107`, `artifacts/dashboard/js/modals/approval.js:118`, `artifacts/dashboard/js/modals/approval.js:122`, `artifacts/dashboard/js/modals/approval.js:173`, `artifacts/dashboard/js/modals/approval.js:240`, `artifacts/dashboard/js/modals/approval.js:260`, `artifacts/dashboard/js/modals/approval.js:333`, `artifacts/dashboard/js/modals/approval.js:495`

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| U1 | Which prototype escalation categories are part of the Product interface? | Scope and contracts for category-specific authorization actions. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "approval.html" --list
```

- [ ] Gate green for this screen
- [ ] Every control in the inventory appears exactly once in the extraction table
- [ ] Every mockup behaviour has a source citation
- [ ] Every simulation is listed
- [ ] No acceptance checkbox is pre-ticked
