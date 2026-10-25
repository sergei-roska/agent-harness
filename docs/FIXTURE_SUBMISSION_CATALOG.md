# Fixture submission catalog

Status: implementation checkpoint under independent review; broad verification and acceptance are pending.

The standalone `SQLiteFixtureSubmissionStore` retains immutable, opaque
`FixtureSubmissionRequest` envelopes in one explicitly selected SQLite file.
It binds each file to one Runtime, records an original registration receipt,
and exposes bounded fixed-watermark discovery. The store does not validate a
FixtureTaskSpec, create a Task or Run, claim work, dispatch, or grant authority.

Use an existing parent directory and a caller-selected path:

```python
from pathlib import Path

from agent_harness.contracts import FixtureSubmissionRequest
from agent_harness.state import SQLiteFixtureSubmissionStore

store = SQLiteFixtureSubmissionStore(Path("state/submissions.sqlite"), "runtime.local")
stored = store.register(request)
same = store.get_submission(stored.receipt.submission_id)
page = store.list_submissions(limit=64)
```

Registration is immutable. Exact normalized retries return the original
request and receipt, including after reopening the database. Reusing a
submission ID with changed content, or submitting another ID for an occupied
Project/Task scope, raises `SubmissionConflict`. A catalog holds at most 1024
entries and raises `SubmissionCatalogFull` for a new request after that limit.
Exact retries and truthful conflicts are checked before the capacity result.

Pages preserve their initial sequence watermark. A later append is visible to
a new scan with no cursor, not to an existing cursor. A page summary exposes
receipt, actor reference, claimed request time, and specification digest; it
does not expose the opaque specification body. Every later consumer must read
and validate the exact retained request again. The catalog has no deletion,
claim, settlement, polling, or Task lookup operation.

The backend validates its own SQLite format identity and schema on every call,
checks global sequence/head consistency, and verifies each selected request
and receipt against canonical JSON and duplicated index fields. It does not
authenticate data against a malicious same-user writer. This standalone
backend accepts an explicit path and does not provide the future e3 facade's
fixed-root mapping or filesystem ownership policy. The approved design and
limits are documented in [the protocol](FIXTURE_SUBMISSION_CATALOG_PROTOCOL.md).

Focused implementation checks are `uv run --locked pytest -q
tests/unit/test_sqlite_submissions.py tests/unit/test_sqlite_format_identity.py`.
