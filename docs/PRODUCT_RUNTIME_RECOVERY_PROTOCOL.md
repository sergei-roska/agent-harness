# Product Runtime abandoned-generation recovery protocol

Status: accepted offline design. Fixed-resource digest calculation, Task-specific workspace identity,
bounded recovery-only scan, configured generation capsule capture, and the Product-only
`FIXED_FAKE_V1` owner basis are implemented (Master Plan sections 125, 126, 128, 154, and 155).
Legacy Product owners without the marker remain fenced. The fixed fake-only basis grants no Codex
or systemd authority. Product recovery can prove an empty provider-process boundary only for this
verified fixed composition; unknown external-action outcomes remain unresolved. Exact-unit evidence
integration, process-boundary recovery, restart acceptance, and M2 exit remain open.

## Purpose and boundary

The Product Runtime parent can launch and observe one fixed fake-only child. If that child exits before a verified STOPPED result, its Task work and process effects may need reconciliation before any later generation may dispatch. A free owner lock, a dead PID, a terminal command, or the current parent-to-child launch binding is not enough to establish that recovery is safe.

Recovery is explicit: a caller registers a START command, the fixed child acquires the owner lock, reconciles the abandoned generation and its Tasks, and only then claims the new generation. There is no PID signaling, adopted process handle, blind provider retry, task dispatch during recovery, or automatic creation of a replacement command. The Product composition stays fake-only until the separate Role, permission, Spending Guard, billing, process-boundary, and live-evidence gates pass.

## Two levels of resource identity

The existing `ProductRuntimeLaunchBinding` is a one-launch race check for the state root, manifest, and control database. Keep that check before `CLAIM_START`; it does not describe the full prior generation and cannot authorize abandoned recovery.

Add a bounded immutable fixed-resource binding for each Product generation. Its canonical digest covers:

- the state-root device and inode;
- the exact manifest device, inode, and SHA-256 of its bytes;
- the device and inode of all eight fixed SQLite stores: control, configuration, Product catalog, Tasks, execution, provider invocations, artifacts, and `product-submissions.sqlite`;
- the device, inode, owner, and mode of the fixed `runtime-owner.lock` file and every pre-provisioned fixed resource directory: runner locks, quota waits, projects, each configured Project workspace root, and the fixed per-Project workspace, workspace-record, Git-home, and runner-lock directories; and
- the Product Runtime identity, explicit Project set, binding-format version, and the mode `PRODUCT_DISPATCH`.

Encode the fields in one versioned, sorted, compact ASCII JSON representation and hash those exact bytes with SHA-256. SQLite journal/WAL companion files are not stable identity members; retain their existing strict type/owner/mode checks and let the SQLite store recover or reject them. The resource factory must not create or replace a required directory while reopening a Runtime for recovery. Provisioning remains a separate operation.

The controller can collect these fixed identities using safe metadata reads and its already pinned manifest. It must not open the other stores. The child opens the existing resource set, computes the same digest from its pinned handles and directory observations, and compares it with the parent-provided digest before any control write or Task discovery. The child also compares the existing root/manifest/control fields as today. This binds the parent observation to the exact full resource set opened by the child.

`CLAIM_START` atomically stores the digest in that generation's immutable `RuntimeOwnerRecord`. Every owner transition retains it. `RecoverAbandoned` must carry the freshly computed digest and the Product-mode store must compare it with the retained generation before changing owner state. A mismatch, missing digest, legacy Product owner without a digest, malformed history, or changed fixed resource fails closed and retains the recovery fence. A clean new generation may use a newly validated manifest only after the prior generation has cleanly stopped or completed recovery. A completed-recovery marker records that reconciliation writes finished; it is not proof that resources remain unchanged on a later retry.

The control journal format version and tables remain unchanged. The optional Product-only field is omitted from EMPTY_OWNER_ONLY and FIXTURE_DISPATCH serialized payloads when absent. Their existing request, owner-history, receipt, and database bytes and transition behavior remain byte-for-byte unchanged. New Product claims require the digest; non-Product claims reject it. Tests must exercise old payload parsing, exact serialized bytes in both existing modes, Product missing/mismatched bindings, and bounded owner history. Never infer a legacy Product binding from current files.

## Task-specific workspace evidence

Task workspaces are created during a generation and cannot be included in its fixed startup digest. Each Product workspace record must instead retain the physical identity of the workspace worktree directory, its worktree Git directory, the configured source repository directory, and the source repository Git directory, alongside the existing Project/Task/path/branch/base-commit binding. `WorkspaceManager` must compare those identities and the exact `.git` target before recovery, checkpoint, inspection, or provider path resolution. A Product workspace record without these identities, a replaced directory, a changed Git target, or a changed Project binding makes that Task unresolved. The non-Product workspace format keeps its current serialized bytes and behavior.

Per-Task runner lock files are dynamic and are not members of the fixed digest. They stay beneath the pinned fixed lock directory; the configured per-Project lock directories are included in the digest. Recovery holds the global owner lock, takes the ordinary per-Task lock using the existing no-follow rules, and requires the prior owner process observation to be freshly ABSENT or DIFFERENT_IDENTITY. MATCH, UNKNOWN, CONTENDED, or an unavailable observation never authorizes recovery; a free lock alone is insufficient.

## Recovery sequence

1. Register and retain the caller's exact pending START command. The parent launches only the fixed child with the current full-resource digest and existing root/manifest/control binding.
2. The child acquires the exact state-root owner lock before recovery. It opens and validates the full pre-existing resource set and refuses any parent/child binding mismatch. It reads the current head and prior owner without mutation.
3. If a prior generation is nonterminal or recovery-fenced, compare its retained full-resource digest with the opened resources. Observe the prior process identity freshly. Only ABSENT or DIFFERENT_IDENTITY can proceed, and the exact owner lock must be held. A live or uncertain process, binding mismatch, lock uncertainty, or malformed state leaves the START pending and fails closed. A terminal FAILED owner with `recovery_only=true` is the durable completion marker described below; do not apply `RecoverAbandoned` to that sealed owner.
4. Before any recovery write or Task scan, require the retained `FIXED_FAKE_V1` basis. If the owner retains a capsule digest, load those exact generation bytes and validate canonical encoding, digest, capsule type, Runtime ID, and generation without consulting current provider settings. Missing or invalid evidence leaves the owner untouched and fenced. Legacy owners without a basis remain fenced; never backfill from current configuration, an orphan capsule, or an empty process journal. Then atomically move an abandoned nonterminal owner to `RECOVERY_REQUIRED` with exact-owner CAS, preserving resource digest, basis, and capsule digest.
5. Scan every configured Project from its first bounded Task page through the end, using the exact Project binding and a fresh page read at each step. For every nonterminal PRODUCT Task, acquire its per-Task lock and call only `ProductRunner.recover(key)`. Do not call `run`, `visit_due_quota_wait`, an adapter, or the normal scheduler during this pass. Task, Run, invocation, authorization-action, and workspace facts remain authoritative; the owner record never substitutes for them.
6. The recovery result must distinguish (a) READY, (b) safely parked for user reconciliation after every relevant process boundary was proven empty, and (c) globally unsafe because process-boundary, store, workspace, page, or identity evidence is missing or uncertain. A verified `FIXED_FAKE_V1` owner with no capsule digest may use the code-owned fake-only empty-boundary proof only for an interrupted Attempt whose exact retained invocation request identity and Attempt lineage match `FakeProviderAdapter`; missing, malformed, or foreign invocation identity stays unresolved before Task mutation. A retained digest requires valid retained capsule bytes first. Legacy owners remain fenced. A future process-bound generation needs fresh exact boundary evidence for every affected profile. The coordinator must explicitly validate the durable Product workspace binding for every nonterminal Task, even when `ProductRunner.recover()` returns READY without inspecting a workspace. Safely parked Tasks remain RECOVERING and cannot be retried; other Tasks may proceed only after the entire scan completes and there is no global boundary uncertainty. Any page error or unsafe result leaves the old owner recovery-fenced and permits no new generation.
7. After a complete scan and no unresolved global uncertainty, atomically record abandoned-owner reconciliation complete as FAILED while retaining `recovery_only=true`. For `FIXED_FAKE_V1`, the verified code-owned fake-only proof establishes that this composition launched no provider process; it does not resolve unknown external-action outcomes. A future process-bound generation must provide fresh exact boundary evidence for every affected profile before this write. This terminal record is durable evidence that reconciliation writes completed. FAILED describes the abandoned owner process; it does not change any Task outcome. A child that performed this scan may continue under the held owner lock after revalidating the full-resource digest and control head immediately before ClaimStart.
8. If a child later finds that terminal completion marker after a prior child exited, it must revalidate the retained execution basis and any retained capsule digest before repeating a complete continuity-validation scan from the first page. `FIXED_FAKE_V1` with no capsule digest may use the code-owned no-provider proof again, but it must validate every interrupted invocation's durable request identity and Attempt lineage against the fixed fake adapter before any Task mutation. A foreign or unverifiable invocation leaves the generation fenced without a new completion write. A retained digest requires exact stored capsule validation. A future process-bound basis requires fresh exact boundary evidence for every affected profile. Compare the same fixed-resource digest, verify every nonterminal Task's durable workspace identity, and re-read Task/Run/invocation/action facts. Idempotent reconciliation writes may be reused, but the previous completion marker alone never authorizes a new generation. Any changed or missing evidence leaves `recovery_only=true` and blocks the START. The Product-mode store also compares the ClaimStart digest with the retained digest when clearing a recovery fence, closing the fixed-resource race between scan and claim.
9. Only after the applicable complete scan may the child prepare a new candidate-generation provider capsule when settings are configured and atomically claim the pending START as the next generation. `CLAIM_START` stores the current full-resource digest, the code-owned `FIXED_FAKE_V1` basis, and the capsule digest when one was captured; absent settings retain no capsule digest. It clears `recovery_only` and publishes READY. The prior owner's history retains its own basis and capsule digest. Before each later Task forward visit, the scheduler must validate that Task's workspace binding as well as call the recovery-ready check. It must still validate current Role/profile restrictions and normal action boundaries before any Task dispatch. The ordinary scheduler starts from the first page; each candidate goes through the existing recovery-ready check before normal forward progress.

For a clean STOPPED prior generation, the owner protocol's verified drain remains authoritative and no abandoned-owner transition is needed. Each Task still goes through normal recovery before forward progress. An expired or otherwise unresolved START remains governed by the existing command deadline and receipt protocol; recovery never extends it.

## Fixed-resource digest upgrade boundary

The Product fixed-resource digest v2 included the existing-only submission queue and did not
change the Runtime control-store schema or format. A v1 generation that reached verified STOPPED
may move to v2 after explicit queue provisioning; the new START pins the v2 set and does not enter
abandoned-owner recovery for the cleanly stopped owner. An abandoned, nonterminal, or
recovery-fenced v1 owner must be recovered or cleanly stopped with the v1 implementation while its
original seven-store set remains intact. After provisioning `product-submissions.sqlite`, v2
recovery computes a different digest and refuses the retained v1 owner.

The current Product fixed-resource digest v3 adds the explicitly provisioned
`product-task-resumes.sqlite` file and pins its device/inode in the parent/child binding. The
Runtime control-store schema remains unchanged. A cleanly STOPPED v2 generation may move to v3 after
explicit resume-store provisioning. An abandoned, nonterminal, or recovery-fenced v2 owner must be
recovered or cleanly stopped with the v2 implementation while its original eight-store set remains
intact. Once the resume store exists, v3 refuses recovery under the retained v2 digest. A v1 owner
must first complete its v1-to-v2 transition. No compatibility migration or safe digest inference is
implemented.

## Failure behavior

- Any resource-binding, control-journal, Task page, workspace, per-Task lock, process identity, or provider-boundary uncertainty prevents terminalizing the old generation and prevents all new dispatch. If reconciliation was already marked complete, uncertainty still prevents ClaimStart; the completion marker is never a substitute for the fresh continuity scan.
- A boundary proven empty with an unknown authorized action outcome parks only that Task for explicit reconciliation; the action is never blindly replayed. Without typed evidence that the boundary is empty, park the whole Runtime.
- Recovery writes are idempotent and are repeated from the first page after a crash. A partial scan never counts as complete.
- A prior owner record with no retained digest is not recoverable automatically. Do not reconstruct the digest from the current root.
- No process is signaled or adopted by PID, or treated as contained from parent exit, owner exit, a zombie, or lock release alone. Any systemd stop is subject to exact provider-boundary evidence; the current fixed child has no such evidence and leaves START fenced.
- Replaced stores, directories, workspaces, or repositories are not repaired or migrated during recovery.

## Required acceptance evidence

Independent acceptance must cover:

- exact canonical resource digest and parent/child replacement races for every fixed store and fixed directory, not only control, manifest, and root;
- atomic generation digest persistence and exact EMPTY_OWNER_ONLY/FIXTURE_DISPATCH byte compatibility, including old history and operation request payloads;
- missing, malformed, mismatched, legacy, or replaced resource bindings remaining fenced without generation allocation;
- old process MATCH/UNKNOWN/zombie refusal, ABSENT/DIFFERENT_IDENTITY handling, lock disagreement, and no PID signaling;
- replacement of workspace, Git directory, repository Git directory, `.git` target, workspace record, and per-Task lock, all refused before recovery can dispatch;
- crashes before and after recovery fencing, during every bounded Project page, after each Task reconciliation, after durable recovery completion, and before/after the next ClaimStart; a retry after completion must revalidate all dynamic workspace identities and process boundaries before it can claim;
- no adapter, Attempt, quota-wait visit, or forward scheduler progress during the recovery-only pass;
- every nonterminal PRODUCT Task discovered from the first page; page errors preserve the fence; safely parked user-reconciliation Tasks are not retried while unrelated Tasks proceed only after complete boundary proof;
- fresh ProcessBoundary evidence for every affected profile; unknown or late provider processes prevent owner recovery and dispatch;
- an installed fake-only child restart scenario with exact receipts, Task/Run/invocation/workspace facts, bounded page work, and no live provider, account mutation, or paid action; and
- no claim of process-tree containment or M2 exit from fake-only evidence.

This protocol does not authorize live provider use, credit spending, account operations, Role activation, main promotion, or remote writes. Full M2 acceptance remains open.
