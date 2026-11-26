# Screen pass: `app-shell.md`

## Inventory

The frame is declared in `index.html` outside the tab and modal fragments. The inventory classifies 10 frame IDs as referenced but undeclared because they live in the frame. The wrapper adds one markup-only ID. Selector rows record scope without IDs. The role cards, switches and counters are repeated by role and have no generated IDs.

| # | Control (`id` / selector) | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `app` | `artifacts/dashboard/index.html:14` | None |
| 2 | `sidebar-overlay` | `artifacts/dashboard/index.html:16` | `artifacts/dashboard/js/layout/sidebar.js:60` |
| 3 | `main-sidebar` | `artifacts/dashboard/index.html:19` | `artifacts/dashboard/js/layout/sidebar.js:59` |
| 4 | `btn-toggle-sidebar-collapse` | `artifacts/dashboard/index.html:23` | `artifacts/dashboard/js/layout/sidebar.js:63` |
| 5 | `.branding-text` | `artifacts/dashboard/index.html:24` | None |
| 6 | `btn-close-sidebar` | `artifacts/dashboard/index.html:26` | `artifacts/dashboard/js/layout/sidebar.js:62` |
| 7 | `.session-status` | `artifacts/dashboard/index.html:28` | None |
| 8 | `.sidebar-section-title` | `artifacts/dashboard/index.html:35` | None |
| 9 | `roles-list-container` | `artifacts/dashboard/index.html:36` | `artifacts/dashboard/js/layout/sidebar.js:2`, `artifacts/dashboard/js/app.js:35` |
| 10 | `.role-card` | `artifacts/dashboard/js/layout/sidebar.js:14` | `artifacts/dashboard/js/layout/sidebar.js:45` |
| 11 | `.role-toggle` | `artifacts/dashboard/js/layout/sidebar.js:21` | `artifacts/dashboard/js/layout/sidebar.js:37` |
| 12 | `.role-counters` | `artifacts/dashboard/js/layout/sidebar.js:25` | `artifacts/dashboard/js/layout/sidebar.js:7`, `artifacts/dashboard/js/state.js:651` |
| 13 | `.role-last-model` | `artifacts/dashboard/js/layout/sidebar.js:32` | `artifacts/dashboard/js/layout/sidebar.js:8`, `artifacts/dashboard/js/state.js:695` |
| 14 | `btn-open-new-ticket` | `artifacts/dashboard/index.html:42` | `artifacts/dashboard/js/modals/ticket-modal.js:613`, `artifacts/dashboard/js/modals/ticket-modal.js:631` |
| 15 | `.header-title` | `artifacts/dashboard/index.html:55` | None |
| 16 | `btn-menu-toggle` | `artifacts/dashboard/index.html:54` | `artifacts/dashboard/js/layout/sidebar.js:61` |
| 17 | `.nav-tabs` | `artifacts/dashboard/index.html:69` | None |
| 18 | `.tab-btn` (Board) | `artifacts/dashboard/index.html:70` | `artifacts/dashboard/js/layout/header.js:3` |
| 19 | `.tab-btn` (Pipelines) | `artifacts/dashboard/index.html:71` | `artifacts/dashboard/js/layout/header.js:3` |
| 20 | `.tab-btn` (Monitor) | `artifacts/dashboard/index.html:72` | `artifacts/dashboard/js/layout/header.js:3` |
| 21 | `.tab-btn` (Decisions & Escalations) | `artifacts/dashboard/index.html:73` | `artifacts/dashboard/js/layout/header.js:3` |
| 22 | `.tab-btn` (Docs) | `artifacts/dashboard/index.html:74` | `artifacts/dashboard/js/layout/header.js:3` |
| 23 | `.tab-btn` (Connections & Models) | `artifacts/dashboard/index.html:75` | `artifacts/dashboard/js/layout/header.js:3` |
| 24 | `btn-open-battlepass` | `artifacts/dashboard/index.html:59` | `artifacts/dashboard/js/modals/battlepass.js:3` |
| 25 | `btn-theme-toggle` | `artifacts/dashboard/index.html:63` | `artifacts/dashboard/js/theme.js:17` |
| 26 | `theme-icon` | `artifacts/dashboard/index.html:64` | `artifacts/dashboard/js/theme.js:5` |
| 27 | `[data-close]` | `artifacts/dashboard/index.html:271` | `artifacts/dashboard/js/app.js:15` |

Controls in this screen: **27** (11 IDs and 16 selector rows).
Of those, never touched by a script: **6**.

## Extraction

Backend paths below are relative to `/api/v1/product`. Frame navigation and local view state use browser controls.

| Control | Trigger | Mockup behaviour (`file:line`) | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `app` | Page load | no handler. Wraps the sidebar and main workspace in a flex frame, stacked at widths of 1023px or less. The document title joins `Role-Agent Console` and `Neumorphic Orchestrator` with a vertical bar. `artifacts/dashboard/index.html:6`, `artifacts/dashboard/index.html:14`, `artifacts/dashboard/index.html:48`, `artifacts/dashboard/css/base.css:17`, `artifacts/dashboard/css/responsive.css:15`, `artifacts/dashboard/css/responsive.css:24` | Client-side layout. |  |
| `sidebar-overlay` | Menu open, backdrop click or sidebar close | The drawer backdrop is hidden on desktop. At 1023px or less it fades in and accepts clicks when `active`. Opening the drawer adds `active`. Clicking the backdrop runs `closeSidebar` and clears both drawer and overlay classes. `artifacts/dashboard/css/responsive.css:5`, `artifacts/dashboard/css/responsive.css:15`, `artifacts/dashboard/css/responsive.css:34`, `artifacts/dashboard/js/layout/sidebar.js:72`, `artifacts/dashboard/js/layout/sidebar.js:84` | Client-side drawer dismissal. |  |
| `main-sidebar` | Load, menu open, close or collapse | Contains branding, operator strip, role roster and New Ticket. On desktop, the expanded width and minimum width are 310px, and both collapse to 80px. At 1023px or less, the expanded fixed drawer declares a 300px width and an 85vw maximum while retaining the base 310px minimum. It starts offscreen and moves onscreen with `open`. `artifacts/dashboard/index.html:19`, `artifacts/dashboard/index.html:28`, `artifacts/dashboard/index.html:34`, `artifacts/dashboard/index.html:41`, `artifacts/dashboard/css/layout/sidebar.css:2`, `artifacts/dashboard/css/layout/sidebar.css:16`, `artifacts/dashboard/css/responsive.css:15`, `artifacts/dashboard/css/responsive.css:52`, `artifacts/dashboard/css/responsive.css:67`, `artifacts/dashboard/js/layout/sidebar.js:65` | Client-side sidebar width and drawer state. |  |
| `btn-toggle-sidebar-collapse` | Click RC | Stops propagation and toggles `collapsed`. Collapsing hides the brand text, operator strip, roster heading, switches, counters, model labels, close button, New Ticket text and full role names. Role icons and the plus button remain. `artifacts/dashboard/index.html:23`, `artifacts/dashboard/js/layout/sidebar.js:65`, `artifacts/dashboard/css/layout/sidebar.css:76`, `artifacts/dashboard/css/layout/sidebar.css:104`, `artifacts/dashboard/css/layout/sidebar.css:153` | Client-side width toggle. |  |
| `.branding-text` | Render | no handler. Shows `Role-Agent Console` and hides in the collapsed sidebar. `artifacts/dashboard/index.html:24`, `artifacts/dashboard/css/layout/sidebar.css:76` | Client-side branding. |  |
| `btn-close-sidebar` | Click close | The cross button is shown in the narrow drawer and hidden when collapsed. Click removes `open` from the sidebar and `active` from the overlay. `artifacts/dashboard/index.html:26`, `artifacts/dashboard/css/responsive.css:8`, `artifacts/dashboard/css/responsive.css:71`, `artifacts/dashboard/css/layout/sidebar.css:76`, `artifacts/dashboard/js/layout/sidebar.js:77`, `artifacts/dashboard/js/layout/sidebar.js:83` | Client-side drawer dismissal. |  |
| `.session-status` | Render | no handler. Hardcodes `Operator: Serghei Rosca` beside a green status dot. `artifacts/dashboard/index.html:28`, `artifacts/dashboard/css/layout/sidebar.css:173` | gap: new source for the displayed operator identity and the meaning of the status dot. `GET /runtime/status` supplies recorded Runtime state. |  |
| `.sidebar-section-title` | Render | no handler. The heading is the literal `9 Standard Roles`. `artifacts/dashboard/index.html:35`, `artifacts/dashboard/css/layout/sidebar.css:76` | gap: Product Role roster behind the heading. |  |
| `roles-list-container` | Bootstrap or sidebar re-render | Builds one card per canned role in roster order (Project Manager, Architect, Developer, DevOps Engineer, Performance Engineer, QA Engineer, Code Reviewer, Security Engineer and Technical Writer). Bootstrap also adds the same role IDs and display names to the Board and Monitor filters and the ticket form. `artifacts/dashboard/js/layout/sidebar.js:2`, `artifacts/dashboard/js/state.js:2`, `artifacts/dashboard/js/state.js:14`, `artifacts/dashboard/js/app.js:3`, `artifacts/dashboard/js/app.js:35` | gap: new Product Role roster read for these views. Role and Agent definitions are available through the operator CLI. |  |
| `.role-card` | Render or click outside its switch | Shows the role icon and display name with a tooltip containing the role ID and Backlog, Pending and Active totals. Clicking outside the switch sets the Board role filter and rerenders the Board. The handler runs at either sidebar width and leaves the current tab selected. `artifacts/dashboard/js/layout/sidebar.js:6`, `artifacts/dashboard/js/layout/sidebar.js:14`, `artifacts/dashboard/js/layout/sidebar.js:44`, `artifacts/dashboard/js/state.js:26` | Client-side Board filter using `GET /projects/{project_id}/tasks`. gap: Product Role roster and task-to-role projection. |  |
| `.role-toggle` | Change | Starts checked for all nine roles from the canned session flags. The `Toggle session routing inclusion` switch only assigns the checkbox value to `state.roleSessions[role]` in memory. `artifacts/dashboard/js/layout/sidebar.js:9`, `artifacts/dashboard/js/layout/sidebar.js:20`, `artifacts/dashboard/js/layout/sidebar.js:37`, `artifacts/dashboard/js/state.js:54` | gap: new session routing inclusion read and update tied to actual routing. |  |
| `.role-counters` | Sidebar render | Counts the in-memory tickets by exact role and status group, independent of the Board filter. Chips show Backlog (`B`), Pending (`P`), Active (`A`), Needs Attention (`!`) and Closed (`C`). The grouping helper puts unknown statuses in Backlog. `artifacts/dashboard/js/layout/sidebar.js:25`, `artifacts/dashboard/js/state.js:81`, `artifacts/dashboard/js/state.js:642`, `artifacts/dashboard/js/state.js:651`, `artifacts/dashboard/js/tabs/board.js:78` | `GET /projects/{project_id}/tasks` supplies stored Task states. gap: new task-to-role projection and mapping from Product states to these groups. |  |
| `.role-last-model` | Sidebar render | Shows the last attempt in the first matching ticket with attempts, using a friendly model name and the provider name in parentheses. Otherwise uses the role's canned default, with `Gemini 2.5 Pro (Google)` as the final fallback. `artifacts/dashboard/js/layout/sidebar.js:32`, `artifacts/dashboard/js/state.js:70`, `artifacts/dashboard/js/state.js:81`, `artifacts/dashboard/js/state.js:111`, `artifacts/dashboard/js/state.js:685`, `artifacts/dashboard/js/state.js:695` | gap: new per-role model/provider display backed by actual attempt records and configured defaults. |  |
| `btn-open-new-ticket` | Click New Ticket or plus | Opens the create form, clears edit and attachment state, resets the form, hides View Details and disables Create Ticket initially. Defaults to Developer, Backlog and Normal. The modal's submit later assigns a random ID and prepends a ticket in memory. `artifacts/dashboard/index.html:42`, `artifacts/dashboard/js/modals/ticket-modal.js:631`, `artifacts/dashboard/js/modals/ticket-modal.js:417`, `artifacts/dashboard/js/modals/ticket-modal.js:438`, `artifacts/dashboard/js/modals/ticket-modal.js:705` | Open the create form locally. `POST /projects/{project_id}/tasks` queues a Product Task. gap: new Backlog draft and editable ticket fields outside the submission contract. |  |
| `.header-title` | Render | no handler. Displays `Workspace` in the header alongside the drawer menu. `artifacts/dashboard/index.html:53` | Client-side title. |  |
| `btn-menu-toggle` | Click menu icon | Visible at 1023px or less. Opens the sidebar and activates the overlay. `artifacts/dashboard/index.html:54`, `artifacts/dashboard/css/responsive.css:11`, `artifacts/dashboard/css/responsive.css:15`, `artifacts/dashboard/css/responsive.css:90`, `artifacts/dashboard/js/layout/sidebar.js:72`, `artifacts/dashboard/js/layout/sidebar.js:82` | Client-side drawer opening. |  |
| `.nav-tabs` | Header render or horizontal scroll | no handler. At widths of 1023px or less, the six tabs sit in a full-width second header row. The strip scrolls horizontally to reveal offscreen tabs, with a hidden scrollbar and a single row of buttons that keep their labels on one line. `artifacts/dashboard/index.html:69`, `artifacts/dashboard/css/responsive.css:15`, `artifacts/dashboard/css/responsive.css:117`, `artifacts/dashboard/css/responsive.css:125`, `artifacts/dashboard/css/responsive.css:180`, `artifacts/dashboard/css/responsive.css:194`, `artifacts/dashboard/css/responsive.css:198` | Client-side responsive navigation. |  |
| `.tab-btn` (Board) | Click Board | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Board pane. Initially active in the markup and `state.activeTab`. `artifacts/dashboard/index.html:70`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95`, `artifacts/dashboard/js/state.js:51` | Switch panes locally. `GET /projects/{project_id}/tasks` supplies Board data. |  |
| `.tab-btn` (Pipelines) | Click Pipelines | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Pipelines pane. `artifacts/dashboard/index.html:71`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95` | Switch panes locally. gap: Product pipeline data. |  |
| `.tab-btn` (Monitor) | Click Monitor | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Monitor pane. `artifacts/dashboard/index.html:72`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95` | Switch panes locally. `GET /runtime/status` supplies recorded Runtime state. gap: Product Monitor log feed. |  |
| `.tab-btn` (Decisions & Escalations) | Click Decisions & Escalations | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Decisions & Escalations pane. `artifacts/dashboard/index.html:73`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95` | Switch panes locally. gap: Product ADR and escalation queues. The Task review route is scoped to a specific result. |  |
| `.tab-btn` (Docs) | Click Docs | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Docs pane. `artifacts/dashboard/index.html:74`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95` | Switch panes locally. gap: Product document catalog and content. |  |
| `.tab-btn` (Connections & Models) | Click Connections & Models | Clears active classes from all tab buttons and panes, marks this button and its target pane active, and records the target in `state.activeTab`. Opens the Connections & Models pane. `artifacts/dashboard/index.html:75`, `artifacts/dashboard/js/layout/header.js:3`, `artifacts/dashboard/css/layout/header.css:95` | Switch panes locally. `GET /codex/profiles` supplies Codex profiles. gap: Product multi-provider catalog and per-role model defaults. |  |
| `btn-open-battlepass` | Click Battle Pass | Shows a lightning icon, `BATTLE PASS` and a static `LVL 12` badge. At 420px or less the label shortens to `PASS`. Click adds `open` to the Battle Pass modal. `artifacts/dashboard/index.html:59`, `artifacts/dashboard/css/responsive.css:162`, `artifacts/dashboard/js/modals/battlepass.js:8` | Open the modal locally. gap: new source of a real level if the badge represents progression. |  |
| `btn-theme-toggle` | Bootstrap or click | Reads `role-console-theme` from local storage, defaulting to dark, applies it on init, and flips dark/light on click. Sets `data-theme` to `light` on the root for light mode, removes it for dark, and saves the choice. `artifacts/dashboard/index.html:63`, `artifacts/dashboard/js/app.js:22`, `artifacts/dashboard/js/theme.js:2`, `artifacts/dashboard/js/theme.js:4`, `artifacts/dashboard/js/theme.js:16` | Client-side theme preference with browser persistence. |  |
| `theme-icon` | Theme apply | Displays the next mode as text, `DARK` in light mode and `LIGHT` in dark mode. `artifacts/dashboard/index.html:64`, `artifacts/dashboard/js/theme.js:4` | Client-side action label. |  |
| `[data-close]` | Bootstrap then click a modal close trigger | On `DOMContentLoaded`, initializes handlers and renders all six tabs and the sidebar. A generic click listener reads each close trigger's target and removes `open` if the modal exists. `artifacts/dashboard/index.html:271`, `artifacts/dashboard/js/app.js:14`, `artifacts/dashboard/js/app.js:22`, `artifacts/dashboard/js/app.js:35`, `artifacts/dashboard/js/app.js:45` | Client-side initialization and modal dismissal. |  |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Operator display name and status meaning | Text and status | Static name and status dot, `artifacts/dashboard/index.html:28`, `artifacts/dashboard/css/layout/sidebar.css:173` | No. Operator identity/display status gap. |
| Role ID, display name and icon | Ordered list of IDs, names and icons | Canned roster, names and icons, `artifacts/dashboard/js/state.js:2`, `artifacts/dashboard/js/state.js:14`, `artifacts/dashboard/js/state.js:26` | Partly. `RoleDefinition` has an ID and name. Product roster exposure and icon metadata are gaps. |
| Session routing inclusion | Boolean per role | All true initially, `artifacts/dashboard/js/state.js:54`, with assignments at `artifacts/dashboard/js/layout/sidebar.js:37` | No. Session routing inclusion gap. Project enabled IDs exist in `ProjectDefinition`. |
| Ticket role, state group and totals | Role ID, five groups and integer counts per role | Canned tickets grouped and counted in `artifacts/dashboard/js/state.js:81`, `artifacts/dashboard/js/state.js:642`, `artifacts/dashboard/js/state.js:651` | Partly. `TaskRecord` has a business state. Task-to-role projection and board grouping are gaps. |
| Displayed model and provider per role | Model and provider strings, with default fallback | Canned defaults and ticket attempt lookup, `artifacts/dashboard/js/state.js:70`, `artifacts/dashboard/js/state.js:111`, `artifacts/dashboard/js/state.js:695` | Partly. Execution and configuration retain provider facts. The per-role lookup and display fallback are gaps. |
| Selected tab, drawer open, sidebar collapsed, theme | Tab key, booleans, light/dark preference | `artifacts/dashboard/js/state.js:51`, `artifacts/dashboard/js/layout/sidebar.js:65`, `artifacts/dashboard/js/layout/sidebar.js:72`, `artifacts/dashboard/js/theme.js:2` | Browser state. Only theme is persisted by this frame. |
| Battle Pass level | Integer display badge | Literal `LVL 12`, `artifacts/dashboard/index.html:61` | No. Progression data gap. |

## Simulation boundary

- [ ] Replace the hardcoded operator name and resolve the status dot's meaning. The name and dot are literals in `artifacts/dashboard/index.html:28` and `artifacts/dashboard/css/layout/sidebar.css:173`. New operator display source.
- [ ] Replace the nine-role roster and its canned names and icons that feed the sidebar and dropdowns. The heading is static. New Product roster source and display metadata. `artifacts/dashboard/index.html:34`, `artifacts/dashboard/js/state.js:2`, `artifacts/dashboard/js/state.js:14`, `artifacts/dashboard/js/state.js:26`, `artifacts/dashboard/js/app.js:7`, `artifacts/dashboard/js/layout/sidebar.js:6`
- [ ] Replace all-true defaults and in-memory checkbox writes with real session routing inclusion. New routing read and update. `artifacts/dashboard/js/state.js:54`, `artifacts/dashboard/js/layout/sidebar.js:37`
- [ ] Replace counts over seeded tickets with real Task counts. The Task list exists. Role attribution and state grouping require a new projection. `artifacts/dashboard/js/state.js:81`, `artifacts/dashboard/js/state.js:642`, `artifacts/dashboard/js/state.js:651`
- [ ] Replace canned attempt, default and hardcoded Gemini labels with actual model/provider data and an agreed fallback. New per-role display lookup. `artifacts/dashboard/js/state.js:70`, `artifacts/dashboard/js/state.js:111`, `artifacts/dashboard/js/state.js:695`
- [ ] The create button leads to an in-memory submit with a random ticket ID. Use the existing Task submission route for queued Tasks. A Backlog draft and edit flow needs a new contract if retained. `artifacts/dashboard/js/modals/ticket-modal.js:631`, `artifacts/dashboard/js/modals/ticket-modal.js:705`
- [ ] If the Battle Pass badge represents progression, replace static `LVL 12` with a new level source. `artifacts/dashboard/index.html:61`

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| S1 | Does the roster expose only approved Product Roles or show the wider prototype roster with unavailable entries? Is a switch a temporary routing preference or a change to configured role availability? | Roster population, toggle scope and persistence. |
| S2 | Does the green dot describe operator presence or Runtime state? | Status data source and label. |
| S3 | How do the Product state and role lineage map to the five sidebar buckets, including Backlog versus Pending and Active versus Needs Attention? | Consistent per-role totals. |
| S4 | Should the model label represent most recent actual use or configured routing when no actual use exists? | Selection and fallback rules for displayed model evidence. |
| S5 | Does New Ticket save a Backlog draft for later dispatch or submit directly to the existing queue? | Create action and persistence boundary. |
| S6 | Is Battle Pass a static Easter egg or a progression feature backed by real level data? | Whether the badge requires a data contract. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "<app shell>" --list
```

- [ ] Gate green for this screen
- [ ] Every control in the inventory appears exactly once in the extraction table
- [ ] Every "Mockup behaviour" cell carries a `file:line`
- [ ] Every simulation is listed in the boundary section
- [ ] No acceptance checkbox anywhere is pre-ticked
