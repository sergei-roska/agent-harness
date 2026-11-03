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
- Tightening restart validation can turn a legal crash window (a store file created zero-length before its first COMMIT) into a permanent START refusal; list every point that creates a file before classifying unknown data as CONFLICT.
- A Runtime projection must derive owner presence from the process observation and lock, never from the control head alone; a dead owner otherwise looks RUNNING and blocks recovery from the UI.
- A post-commit check must never turn a committed write into "not recorded"; split pre-commit validation (fail) from post-commit reads (report committed, status unavailable).
- The wheel embeds README.md as metadata, so a docs-only commit changes its hash; pin acceptance evidence hashes to the exact build commit.
- Source-string UI tests and route mocks do not prove behavior or visual state (a disabled primary button looked enabled under passing tests); milestone UI evidence needs a real browser against the installed API.
- Guard provider request params by allowlisting keys per method, not by rejecting known-bad values: open schema fields (config overrides, profiles, paths) become bypasses, and so do nested union values inside allowed keys (input items carrying file paths or connector mentions). Native CLIs also load side files such as `$CODEX_HOME/.env`; check every file the binary reads, not only its config. Validate hand-written protocol payloads (decline/fallback answers) against the generated schema, never against the author's own test literals.
- An "additive" optional field on a contract model changes every digest computed from model_dump; exclude it when unset and pin a cross-version digest test before claiming backward compatibility.
- Classify billing/quota from provider data with allowlists and strict types; a denylist or an `is True` check fails open on malformed or unrecognized values.
