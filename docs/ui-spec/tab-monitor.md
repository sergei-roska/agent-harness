# Screen pass: `monitor.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `tab-monitor` | `artifacts/dashboard/tabs/monitor.html:1` | No direct ID lookup |
| 2 | `monitor-type-filter` | `artifacts/dashboard/tabs/monitor.html:4` | `artifacts/dashboard/js/tabs/monitor.js:6` |
| 3 | `monitor-role-filter` | `artifacts/dashboard/tabs/monitor.html:9` | `artifacts/dashboard/js/tabs/monitor.js:7` |
| 4 | `monitor-level-filter` | `artifacts/dashboard/tabs/monitor.html:12` | `artifacts/dashboard/js/tabs/monitor.js:8` |
| 5 | `btn-clear-logs` | `artifacts/dashboard/tabs/monitor.html:18` | `artifacts/dashboard/js/tabs/monitor.js:46` |
| 6 | `monitor-logs` | `artifacts/dashboard/tabs/monitor.html:20` | `artifacts/dashboard/js/tabs/monitor.js:3` |

Controls: 6. Never directly touched by script: 1 (`tab-monitor`).

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `tab-monitor` | Shell navigation | Section wraps monitor; no screen-specific handler (`artifacts/dashboard/tabs/monitor.html:1`). | Show screen through shell navigation. | |
| `monitor-type-filter` | Change | All, agent or system; missing type inferred from system role; combines with role and level (`artifacts/dashboard/tabs/monitor.html:4`, `artifacts/dashboard/js/tabs/monitor.js:13`, `artifacts/dashboard/js/tabs/monitor.js:48`). | Filter displayed logs; gap: unified log source. | |
| `monitor-role-filter` | Change | All or a role from fixture roster, combined with other filters; no separate system option (`artifacts/dashboard/tabs/monitor.html:9`, `artifacts/dashboard/js/app.js:7`, `artifacts/dashboard/js/tabs/monitor.js:16`, `artifacts/dashboard/js/tabs/monitor.js:49`). | Filter by available role; gap: unified log source. | |
| `monitor-level-filter` | Change | All, info, warning or error; combined with other filters (`artifacts/dashboard/tabs/monitor.html:12`, `artifacts/dashboard/js/tabs/monitor.js:17`, `artifacts/dashboard/js/tabs/monitor.js:50`). | Filter displayed levels; gap: unified log source. | |
| `btn-clear-logs` | Click | Replaces entire in-memory log array with empty array, including filtered-out entries, then rerenders (`artifacts/dashboard/js/tabs/monitor.js:51`). Reload restores fixtures (`artifacts/dashboard/js/state.js:398`). | Gap: clear semantics and log source. | Does Clear remove only the view or persisted history? |
| `monitor-logs` | Initial render or change | Renders matching rows or empty container; no empty-state message (`artifacts/dashboard/js/app.js:39`, `artifacts/dashboard/js/tabs/monitor.js:21`). | Gap: no unified Product monitor log projection; Task detail provides current Task journal and Run summary only (`src/agent_harness/control_plane/product_api.py:1977`). | |
| `.log-line` generated | Display | Shows time, SYS/AGT badge, role name and ID tooltip, ticket and message, with level class; no click handler (`artifacts/dashboard/js/tabs/monitor.js:21`, `artifacts/dashboard/css/tabs/monitor.css:30`). | Display matching source data when available. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Log time, type, role, ticket, message, level | strings | `artifacts/dashboard/js/state.js:398` | No unified monitor feed; Task detail is narrower (`src/agent_harness/control_plane/product_api.py:1977`). |

## Simulation boundary

- [ ] Seven canned logs, including health and errors, are in-memory examples, not observations (`artifacts/dashboard/js/state.js:398`). Clear only changes that array (`artifacts/dashboard/js/tabs/monitor.js:51`).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| M1 | Does Clear remove only the view or persisted history? | Real clear semantics. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "monitor.html" --list
```

- [ ] IDs occur once in the extraction table.
- [ ] Acceptance pending.
