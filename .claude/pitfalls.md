# Development pitfalls

- Multi-store coordinators: evaluate every eligibility rule on the exact head whose revision becomes the CAS expected revision; a pre-check on an earlier read is only advisory.
- Before adding a step that closes a store or record to further writes, confirm every earlier multi-commit writer can still finish by re-invocation, or gate the closing step on its completion.
- Never rely on a model validator for chronology of a value the code itself just raised with max(); compare the source timestamps directly.
- Settlement checks that use Run-level fields (such as checkpoint_ref) assume the one-Attempt offline bridge; revisit them when the Attempt model changes.
- When adding a LangGraph graph or checkpointer, name its single writer (a lock) and scope tracing suppression explicitly; LangGraph enforces neither.
- Runtime control head keeps only active (PENDING/UNKNOWN) commands; after READY the START lives only in history. Check settled command facts with get_history_at, never on the live head.
- Ruff format also checks Python code blocks in Markdown docs; run `ruff format --check .` after editing a doc with code samples.
- "Same final state" acceptance must exclude wall-clock fields stamped by adapters and must name the fail-closed crash windows that legitimately end elsewhere.
- Never run a guard whose cost grows with retained history inside a fixed small time budget; bound it by the command deadline and test it with non-empty history.
- Do not call a restart gate that refuses all unclosed work "recovery" without listing every crash window it leaves permanently blocked.
