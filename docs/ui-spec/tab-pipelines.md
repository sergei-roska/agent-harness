# Screen pass: `pipelines.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `tab-pipelines` | `artifacts/dashboard/tabs/pipelines.html:1` | No direct ID lookup; shell tab selection |
| 2 | `pipelines-container` | `artifacts/dashboard/tabs/pipelines.html:2` | `artifacts/dashboard/js/tabs/pipelines.js:3` |

Controls: 2. Never directly touched by script: 1 (`tab-pipelines`).

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `tab-pipelines` | Shell navigation | Section contains pipeline list; no screen-specific handler (`artifacts/dashboard/tabs/pipelines.html:1`, `artifacts/dashboard/js/tabs/pipelines.js:2`). | Show screen through shell navigation. | |
| `pipelines-container` | Initial render | Maps in-memory pipelines into cards with name, ID, ordered role steps, status and arrows; unknown role names fall back to role ID and missing icons to empty; no click handler (`artifacts/dashboard/js/tabs/pipelines.js:3`, `artifacts/dashboard/js/tabs/pipelines.js:6`, `artifacts/dashboard/js/tabs/pipelines.js:9`, `artifacts/dashboard/js/tabs/pipelines.js:23`; `artifacts/dashboard/js/app.js:38`). Chain scrolls horizontally (`artifacts/dashboard/css/tabs/pipelines.css:25`). | Gap: no Product API pipeline instance/list projection. New live source needed before presenting these as real. | What is a pipeline instance in Product? |
| `.pipeline-card` / `.pipeline-step` generated | Display | Cards and steps are divs; status is text and CSS class, role title and icon displayed; no handlers (`artifacts/dashboard/js/tabs/pipelines.js:11`, `artifacts/dashboard/js/tabs/pipelines.js:23`; `artifacts/dashboard/css/tabs/pipelines.css:45`). | Display ordered information when an authoritative source exists. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Pipeline ID, name, ordered steps with role and status | strings, array | `artifacts/dashboard/js/state.js:376` | No pipeline list contract; Task projections are not this list (`src/agent_harness/control_plane/product_api.py:1912`). |

## Simulation boundary

- [ ] Pipeline instances, role names and statuses are static fixtures (`artifacts/dashboard/js/state.js:14`, `artifacts/dashboard/js/state.js:376`); they do not establish live Roles or runtime execution.

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| P1 | What is a pipeline instance in Product? | Live pipeline data and scope. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "pipelines.html" --list
```

- [ ] IDs occur once in the extraction table.
- [ ] Acceptance pending.
