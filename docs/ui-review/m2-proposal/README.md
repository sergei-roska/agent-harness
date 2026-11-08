# M2 UI proposal

Status: static design proposal prepared for M2-U1 review on 2026-11-09. It is not accepted product
UI, a Control Plane implementation, or evidence that any account, Task, or Runtime operation works.

## Preview

Open `index.html` directly in a browser, or serve the repository root and open
`/docs/ui-review/m2-proposal/`. The preview has no dependencies or external assets. Navigation and
theme switching are local presentation behavior only; buttons for provider, Task, and Runtime
operations are disabled.

## Proposed states

- Overview shows Runtime stopped, fixture Tasks, and unknown provider/quota/billing evidence.
- Tasks show approval-wait and recovery states, progress, and an unavailable result/action path.
- Accounts show a present-but-unverified profile, unknown quota/billing, and credit use off and
  disabled.
- Runtime controls are separate from Task controls and explain why they are unavailable.
- Light/dark themes use the accepted M1 semantic colors and soft raised/inset surfaces. The narrow
  layout keeps page navigation reachable.

## Decisions for review

- Confirm the page grouping and navigation for the M2 first-release scope.
- Confirm whether the overview should lead with Tasks or Runtime state.
- Confirm the account profile state and unavailable-action explanations.
- Confirm whether the Task detail's approval-wait and recovery presentation is clear.
- Confirm the disabled credit control and separate Runtime controls.

This artifact is fixture design data only. It makes no provider call, account change, Task write,
Runtime command, or network request.
