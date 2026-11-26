# Agent Harness - UI Design Brief

Status: the user accepted the [review prototype](ui-review/README.md) as the visual and navigation basis for M1 on 2026-10-29. This approves its soft raised/inset surfaces, light/dark token direction and project-scoped sidebar navigation. Product frontend behavior remains unimplemented and needs separate verification; the prototype is fixture data.

The owner-authored [dashboard](../artifacts/dashboard) is the source for the
Product rebuild. See the [Product UI screen passes](ui-spec/README.md) for
its layout and behavior. The M1 fixture acceptance recorded above still
describes the existing shell.

## 1. Required direction

The user explicitly requires a beautiful interface, convenient movement between pages, light and dark themes, and neumorphic design (also described as neomorphism). These are requirements for the basic first release. A small initial feature set must still have a coherent visual design.

Use softly raised and inset surfaces, balanced highlights/shadows, consistent rounding, restrained color accents, and deliberate spacing. Avoid making every element appear equally raised. Information hierarchy and interaction clarity determine where elevation is useful. The old prototype's UI is not an approved layout and must not be copied.

Framework choice, exact palette, typography, density, logo, icons and motion remain design decisions. Do not select a large frontend framework merely to achieve the visual style.

## 2. Navigation and project context

The design must make the active project, current page, Runtime state and relevant task state clear. Separate global settings from project-specific settings so a user can understand the scope of an edit before saving.

Required application areas follow the specification: Dashboard, Projects/instructions, Roles & Agents, Plugins, MCP Servers, Skills Matrix, Accounts & Providers, Execution Policy, Security & Spending, Tasks & Runs, and Configuration History. The initial release exposes the areas relevant to its accepted scope. Future functionality must not masquerade as working controls.

The navigation proposal must demonstrate:

- Moving from project configuration to effective-context preview, task submission, run details and results without losing project context.
- A clear active-page indicator and predictable browser Back/Forward behavior.
- Reachable global controls, project selection and theme switching.
- A usable collapsed/narrow layout and preservation of form drafts or an explicit unsaved-change warning.
- Separation of Runtime start/stop from task submission/cancellation.

The final navigation pattern, page grouping and responsive breakpoints are reviewed with the user in M0-07.

## 3. Light and dark themes

Define semantic tokens for background, surface/elevation, inset fields, text, muted text, border, accent, focus, success, warning, danger and disabled state. Both themes use the same component/state vocabulary with theme-specific values. Shadows alone cannot communicate selection or status.

Proposed theme behavior: start from the system preference, allow explicit light/dark selection, persist the user's choice, and avoid an incorrect-theme flash. Verify this behavior in the selected frontend stack before acceptance.

Do not derive dark mode by mechanically inverting light colors. Review form fields, tables, progress indicators, overlays and focus states independently in each theme.

## 4. Readability and interaction

Design acceptance must include readable text and visible keyboard focus. Use normal-text contrast of at least 4.5:1 and large-text contrast of at least 3:1 as the baseline, following [W3C Contrast (Minimum)](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html). Keyboard-operable controls must show a persistent visible focus indicator when focused, following [W3C Focus Visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html). These checks alone do not establish full WCAG conformance.

Define default, hover, focus, pressed, selected, disabled, loading, success and error states where applicable. Explain unavailable actions in text. Preserve keyboard operation and meaningful labels; icons, shadows and color are supporting signals.

Use semantic headings, understandable field labels, readable line lengths and consistent spacing. Support zoom/reflow and reduced-motion preference. Detailed density and sizing remain design-review decisions, not arbitrary constants in application pages.

## 5. State and data honesty

- Show task waiting reasons and the difference between Runtime stopped, queued work, quota wait, approval wait, recovery and failure.
- Show quota observation source/time/freshness. Unknown or stale values must not be styled as confirmed remaining allowance.
- A reset countdown expresses an observed hint, not a guarantee of availability.
- Ordinary refresh must not perform a model turn. Any future explicit diagnostic model probe needs a clear label, expected effect and appropriate authorization.
- A connected integration is not blanket write permission. Approval requests show the action, affected project/account, scope and consequences.
- Show configuration version, validation errors and unsaved changes where useful. Do not expose secrets, implementation internals or raw protocol noise in ordinary user flows.

## 6. Design review deliverables

Before substantial frontend implementation, prepare reviewable artifacts for:

1. Visual foundations and representative components in both themes.
2. An application shell with page/project navigation.
3. Project configuration with project/Role textareas and effective-context preview.
4. Task/run detail with progress, result and cancellation.
5. Account/quota and approval states, including unknown/stale/error cases relevant to the proposed first release.

Review the visual direction with the user, record decisions, then implement a small representative slice. Check it in the browser before expanding the component set or page count. No design-tool destination is presumed; choose the artifact format for the review when that work begins.

## 7. UI acceptance evidence

Record representative light/dark screenshots, a working navigation flow, keyboard/focus checks, contrast checks, narrow-layout behavior and the actual empty/loading/error/wait states. A style description or screenshot alone is not evidence of working navigation or accessible interaction.

Once the first representative slice is accepted, reuse its tokens and components. A subsequent page should extend the system deliberately rather than invent its own palette, shadows and controls.
