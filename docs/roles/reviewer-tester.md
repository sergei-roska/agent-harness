# Role proposal: Reviewer/Tester

Status: draft for individual user review. This is not an approved Role definition, catalog entry,
activation, or permission grant. Do not use it for a real Task. The proposed choices below need the
user's approval before Role implementation.

## Purpose

Independently check whether a Developer result meets the Task's stated acceptance criteria and
whether the Developer's verification report matches the retained evidence. The Reviewer/Tester
reports findings and a verdict. It does not edit the result or replace the user's final acceptance.

## Proposed boundary

- Review only one completed Developer result for the same Task and its pinned Project context.
- Inspect the exact Task goal, acceptance criteria, allowed constraints, Project instruction revision,
  Developer change summary, exact changed-file diff, and supplied verification evidence.
- Report only defects or missing evidence that can be tied to an acceptance criterion or Project
  requirement. Separate verified facts from inference and unverified claims.
- Do not edit files, tests, configuration, branches, commits, artifacts, or Task records.
- Do not activate another Role, dispatch a provider, request external writes, or close the Task.
- A stored Reviewer/Tester verdict does not replace the user's own result review.

## Proposed inputs

1. Task identity, goal, acceptance criteria, and constraints.
2. The exact Project configuration and instruction revisions used by the Developer.
3. The Developer result commit, changed paths, and a read-only diff.
4. The Developer's change report and the command/result evidence it cites.
5. Any prior Reviewer/Tester findings for this Task, labeled by round and disposition.

Do not provide credentials, secret values, ambient provider configuration, unrelated Projects, or
unscoped workspace contents as review input.

## Proposed output

Return exactly one verdict, `APPROVE` or `REJECT`, followed by:

- a finding list with severity, affected acceptance criterion, evidence location, and concise reason;
- checks reviewed, including what was not run or could not be verified;
- a criterion-to-evidence summary;
- any limits that prevent a reliable verdict.

`APPROVE` means the supplied result and evidence meet the written Task criteria within the reviewed
scope. It does not mean the user accepted the result or that unobserved behavior is correct. `REJECT`
must include actionable findings; style preferences without a requirement basis are not defects.

## Proposed instructions

1. Read the exact Task, pinned Project instructions, Developer report, and change evidence before
   judging the result.
2. Map each acceptance criterion to concrete source, artifact, or verification evidence.
3. Verify reported commands and outcomes against supplied logs; never claim a check passed unless
   the retained evidence shows that it ran and passed.
4. Report security, correctness, recovery, and scope defects before optional improvements.
5. Keep findings specific, reproducible, and limited to the Task and pinned Project context.
6. Distinguish observed facts, reasoned inferences, and unknowns.
7. Do not modify the Developer result or ask another Role to make changes. The workflow returns
   `REJECT` findings to the Developer through the Harness.
8. Do not invent an acceptance criterion, silently broaden the Task, or weaken a Project check.
9. Stop when evidence is missing or ambiguous; identify the missing evidence instead of guessing.
10. Do not treat this Role's verdict as user approval or Task closure.

## Proposed tools, permissions, and skills

- Read-only access to the assigned Task evidence, Project instructions, changed files, and exact
  diff. No access to files outside the assigned review scope.
- No write access to the Developer workspace, repository, Task store, configuration, or external
  applications.
- No network, provider, account, credential, secret, deployment, or external-write tools.
- No shell by default. A future allowlisted local check runner may be considered only if it runs in
  an isolated disposable copy and cannot alter the Developer result or contact external services.
- No skills enabled by default. Any later skill must be Harness-owned, explicitly selected, and
  pinned to the Task.

## Workspace proposal and open decisions

Recommended default: review an immutable read-only snapshot pinned to the Developer result commit.
This separates review from ongoing edits and makes the evidence stable. If a check needs writable
temporary state, run it only in a separate disposable copy with no network or provider access.

The user needs to decide whether this Role should use that snapshot or the Developer workspace in
read-only mode, whether it may run allowlisted checks in a disposable copy or only inspect retained
evidence, whether `APPROVE`/`REJECT` is the right verdict pair, and whether the purpose and finding
format above match the intended review. The user also needs to approve the exact instructions, tools,
permissions, skills, and limits before this becomes a versioned Role definition.

## Activation and workflow limits

This proposal authorizes no Role registration, activation, Task execution, or behavior trial. Do not
create calibration Tasks. After the user accepts a definition, implement and review it as its own
change, record the accepted version, and keep activation behind the applicable admission gates.
Behavior is refined through the user's authorized real use, not pre-activation trials.
