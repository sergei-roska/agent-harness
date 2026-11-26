# Screen pass: `connections.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | btn-add-provider | tabs/connections.html:4 | js/modals/provider-modal.js:395 |
| 2 | providers-grid | tabs/connections.html:6 | js/tabs/connections.js:102 |
| 3 | role-defaults-body | tabs/connections.html:22 | js/tabs/connections.js:196 |
| 4 | tab-connections | tabs/connections.html:1 | no script reference |

Controls: 4; never touched: 1, the tab container.

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| tab-connections | Navigation | Section contains provider grid and role defaults; no direct handler (artifacts/dashboard/tabs/connections.html:1). | Render screen. | |
| btn-add-provider | Click | Opens reset add modal with default preset (artifacts/dashboard/js/modals/provider-modal.js:419). | See provider modal; Codex creation exists. | |
| providers-grid | Render | Maps in-memory providers to name, icon, tag, method, status, static daemon description and actions (artifacts/dashboard/js/tabs/connections.js:101). | GET /api/v1/product/codex/profiles; gap: other providers and prototype card fields. Never infer connection or dispatch from decoration. | P1 |
| .btn-connect | Click, generated | Opens edit if available, otherwise sets status connected in memory (artifacts/dashboard/js/tabs/connections.js:118, artifacts/dashboard/js/tabs/connections.js:146). | Codex login returns terminal guidance; observe and verify are separate operations. Gap: equivalent generic connection. | P1 |
| .btn-reauth | Click, generated | Opens edit if available, otherwise alerts successful handshake without one (artifacts/dashboard/js/tabs/connections.js:110, artifacts/dashboard/js/tabs/connections.js:164). | Codex login guidance and explicit non-turn verification; no simulated success. | |
| .btn-disconnect | Click, generated | Sets disconnected in memory and rerenders (artifacts/dashboard/js/tabs/connections.js:157). | Codex disable exists, with active owner, in-use and unresolved credential-change guards; it is not logout. | |
| .btn-remove-provider | Click, generated for non-core | Confirmation removes memory record, resets matching role defaults to Gemini Pro and rerenders (artifacts/dashboard/js/tabs/connections.js:174). | Gap: profile deletion and reassignment; do not silently replace with Gemini. | P1 |
| role-defaults-body | Render | Displays fixture Roles, provider, model, effort and Ready/Offline from fixture connection status (artifacts/dashboard/js/tabs/connections.js:196; artifacts/dashboard/js/state.js:1). | Gap: editable Role defaults Product API; do not activate fixture Roles. | P1 |
| .role-provider-select | Change, generated per Role | Sets provider and first fixture model, rerenders table and sidebar (artifacts/dashboard/js/tabs/connections.js:255). | Gap: product Role assignment API. | P1 |
| .role-model-select | Change, generated per Role | Sets model in memory and rerenders sidebar (artifacts/dashboard/js/tabs/connections.js:267). | Gap: product Role model assignment API. | P1 |
| .role-tier-select | Change, generated per Role | Sets max/elevated/default in memory (artifacts/dashboard/js/tabs/connections.js:243, artifacts/dashboard/js/tabs/connections.js:275). | Gap: product Role effort assignment API. | P1 |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Provider id, name, tag, method, status | strings | artifacts/dashboard/js/state.js:65; artifacts/dashboard/js/tabs/connections.js:128 | Codex profiles have identity and credential state; generic provider card fields are gaps. |
| Role, provider, model, tier, routing status | strings | artifacts/dashboard/js/state.js:70; artifacts/dashboard/js/tabs/connections.js:196 | Gap: editable Product API and fixture roster is not approved product Roles. |

Codex routes are defined in `src/agent_harness/control_plane/product_api.py:1771`. GET is read-only; unknown quota must remain unknown. Observe reconciles local metadata without a provider call; verify is a separate non-turn check and may be unavailable. Login returns a terminal command and starts no process. Enable requires eligible credentials; enable/disable can be refused. Credit-use accepts `{"allowed": false}`; enabling is refused until Spending Guard exists (`src/agent_harness/control_plane/product_api.py:1803`, `:1818`, `:1830`, `:1842`, `:1856`, `:1869`).

Visual source: responsive grid and table in artifacts/dashboard/css/tabs/connections.css:1 and artifacts/dashboard/css/responsive.css:273.

## Simulation boundary

- [ ] Fixture providers and defaults are initialized in memory (artifacts/dashboard/js/state.js:65); model options are hardcoded (artifacts/dashboard/js/tabs/connections.js:3).
- [ ] Connected/Ready labels and daemon description are derived from fixture state, not a probe (artifacts/dashboard/js/tabs/connections.js:108, artifacts/dashboard/js/tabs/connections.js:140, artifacts/dashboard/js/tabs/connections.js:200).
- [ ] Connect fallback, reauth alert, disconnect, removal and role edits only mutate memory or alert (artifacts/dashboard/js/tabs/connections.js:146, artifacts/dashboard/js/tabs/connections.js:157, artifacts/dashboard/js/tabs/connections.js:164, artifacts/dashboard/js/tabs/connections.js:174, artifacts/dashboard/js/tabs/connections.js:255).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| P1 | What is the intended scope of non-Codex providers and per-Role routing shown here? | Product implementation beyond current supported Codex profile operations and approved Roles. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "connections.html" --list
```

- [ ] Gate green for this screen
- [ ] Every inventory ID appears once in the extraction table
- [ ] Every behaviour has a prototype citation
- [ ] Every simulation is listed
- [ ] Acceptance boxes remain unchecked
