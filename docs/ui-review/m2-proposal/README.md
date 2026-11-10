# M2 UI proposal

Status: the user accepted this static M2-U1 design on 2026-11-10, including its page grouping,
overview, account and Task states, separate Runtime controls, and disabled credit control. It is
not a Control Plane implementation or evidence that any account, Task, or Runtime operation works.
Implementation and its accessibility, responsive, and end-to-end checks remain open.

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

## Accepted review scope

- Page grouping and navigation for the M2 first-release scope.
- Overview emphasis and account profile state and unavailable-action explanations.
- Task detail approval-wait and recovery presentation.
- Disabled credit control and separate Runtime controls.

This artifact is fixture design data only. It makes no provider call, account change, Task write,
Runtime command, or network request.
