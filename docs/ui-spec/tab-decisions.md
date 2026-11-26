# Screen pass: `decisions.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `tab-decisions` | `artifacts/dashboard/tabs/decisions.html:1` | No direct ID lookup |
| 2 | `adr-count` | `artifacts/dashboard/tabs/decisions.html:6` | `artifacts/dashboard/js/tabs/decisions.js:50` |
| 3 | `adr-list` | `artifacts/dashboard/tabs/decisions.html:8` | `artifacts/dashboard/js/tabs/decisions.js:49` |
| 4 | `escalation-count` | `artifacts/dashboard/tabs/decisions.html:16` | `artifacts/dashboard/js/tabs/decisions.js:74` |
| 5 | `escalation-list` | `artifacts/dashboard/tabs/decisions.html:18` | `artifacts/dashboard/js/tabs/decisions.js:73` |

Controls: 5. Never directly touched by script: 1 (`tab-decisions`).

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `tab-decisions` | Shell navigation | Two scrollable panes; no screen-specific handler (`artifacts/dashboard/tabs/decisions.html:1`, `artifacts/dashboard/css/tabs/decisions.css:2`, `artifacts/dashboard/css/tabs/decisions.css:30`). | Show through shell navigation. | |
| `adr-count` | Render | Displays length of fixture decisions followed by Decisions (`artifacts/dashboard/js/tabs/decisions.js:69`). | Gap: authoritative ADR list/count. | |
| `adr-list` | Render | Maps fixture decisions into cards; no empty-state text (`artifacts/dashboard/js/tabs/decisions.js:51`). | Gap: authoritative ADR list. | What records qualify as ADRs? |
| `.adr-card` generated | Display | ID, title, role with tooltip, summary, static Locked ADR / Permanent label and date; no click handler despite hover styling (`artifacts/dashboard/js/tabs/decisions.js:52`, `artifacts/dashboard/css/tabs/decisions.css:50`). | Display supported record fields; do not claim permanence from fixture label. | |
| `escalation-count` | Render | With both list and count present, zero uses done class and zero actions; otherwise singular/plural count and waiting class (`artifacts/dashboard/js/tabs/decisions.js:73`, `artifacts/dashboard/js/tabs/decisions.js:133`). | Gap: pending escalation projection. | |
| `escalation-list` | Render | Empty list says no pending escalations and asserts pipelines run autonomously; otherwise maps cards, using type fallback and ordered preview branches (`artifacts/dashboard/js/tabs/decisions.js:75`, `artifacts/dashboard/js/tabs/decisions.js:81`, `artifacts/dashboard/js/tabs/decisions.js:90`). | Gap: pending escalations; an empty list alone does not establish pipeline state. | |
| `.escalation-card[data-id][data-type]` generated | Click | Displays ID, type, role, reason, preview, ticket ID, optional urgency and review hint; command takes precedence over type-specific preview; clicks open approval modal by ID, ticket text has no independent link (`artifacts/dashboard/js/tabs/decisions.js:90`, `artifacts/dashboard/js/tabs/decisions.js:107`, `artifacts/dashboard/js/tabs/decisions.js:136`). See [approval modal](modal-approval.md). | Gap: general escalation list and modal binding; existing Product Task review API is narrower (`src/agent_harness/control_plane/product_api.py:2057`). | Which escalation types belong to Product? |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| ADR ID, title, role, summary, date | strings | `artifacts/dashboard/js/state.js:407` | No ADR listing contract. |
| Escalation ID, type, role, reason, ticket, urgency and optional type-specific preview | strings and optional objects/arrays | `artifacts/dashboard/js/state.js:423`, `artifacts/dashboard/js/tabs/decisions.js:90` | No general escalation list contract; Task review decision is narrower (`src/agent_harness/control_plane/product_api.py:2057`). |

## Simulation boundary

- [ ] ADRs and escalations are fixture arrays (`artifacts/dashboard/js/state.js:407`, `artifacts/dashboard/js/state.js:423`). Preview retry count and empty-state pipeline claim are literal strings (`artifacts/dashboard/js/tabs/decisions.js:77`, `artifacts/dashboard/js/tabs/decisions.js:97`). Modal resolution mutates fixture state and rerenders (`artifacts/dashboard/js/modals/approval.js:572`).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| D1 | What records qualify as ADRs? | Real ADR source and semantics. |
| D2 | Which escalation types belong to Product? | Real escalation scope and binding. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "decisions.html" --list
```

- [ ] IDs occur once in the extraction table.
- [ ] Acceptance pending.
