# M1 UI design preview

Status: the user accepted this visual direction and navigation as the basis for M1 on 2026-10-29. The reviewed source is `1eda7ca`. This artifact remains a static fixture, not the product UI or a backend. It does not execute Tasks, call a provider, save project configuration, or contact a service. Product implementation and operating behavior need separate acceptance.

## Review

Open `index.html` directly in a browser, or run `python3 -m http.server 8000` from the repository root and visit `http://localhost:8000/docs/ui-review/`. There are no external assets, fonts, scripts, dependencies, or network calls. A visible `Design preview - fixture data` marker is present on every page.

The proposed shell keeps the active project, page navigation, Runtime lifecycle and theme control reachable. Hash routes support browser Back and Forward. On narrow screens, navigation becomes an explicit menu. Project selection is kept in the shell while navigating among Overview, Project configuration, Tasks, Task and run detail, and Configuration history.

Project configuration shows separate project, role and optional agent instruction fields beside a locally assembled effective-context preview. Each selectable project has a separate in-memory draft; switching projects preserves pending edits and marks them unsaved. Project identity remains visible in the configuration, task, detail and history views. Task detail shows progress, fixture result and validation evidence, cancellation, and a state selector for queued, running, completed, cancelled, recovery and error. Runtime start/stop is separate from fixture task submission and cancellation. Submission, configuration edits and lifecycle changes only affect the visible preview state.

## Visual proposal

Semantic CSS custom properties define canvas, surfaces, inset fields, text, muted text, borders, accent, status, disabled and focus colors. Raised cards and inset form controls use restrained soft shadows; labels, borders, status text and shapes also communicate hierarchy and state. Theme is applied from guarded local storage or the system preference in the document head before styles render, can be switched explicitly, and persists in local storage. Both themes use the same components and states.

The preview labels provider quota as unknown and explicitly states that no remaining allowance or reset is confirmed. Provider actions, rollback, approvals and broader catalog administration are described as unavailable where relevant. Role labels in instruction examples are fixture text, not approved product Roles.

## Checks

This is a standalone HTML/CSS/JavaScript artifact with no package or application command. Playwright browser review passed for theme persistence and system default, keyboard focus, responsive layout, hash Back/Forward, project draft isolation, all six task states, recovery cancellation guard and zero external requests. Measured normal-text contrast is at least 4.59:1 in light mode and 4.76:1 in dark mode across body, muted and inset text, selected navigation, success/warning/error labels, focus and primary/disabled buttons. Screenshots are in `/tmp/agent-harness-m1-completion/ui-review/`: `light-overview.png`, `dark-task-detail.png` and `narrow-task-detail.png`. The artifact itself is not evidence that the product UI or Runtime is implemented.
