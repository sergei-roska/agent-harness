"""Standalone durable Product Task resume storage checks."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_harness.contracts import ProductTaskResumeRequest, RunScope
from agent_harness.state import (
    ProductTaskResumeAttemptBaseline,
    ProductTaskResumeBaseline,
    ProductTaskResumeClaim,
    ProductTaskResumeClaimEventDraft,
    ProductTaskResumeClaimPage,
    ProductTaskResumeClaimPageCursor,
    ProductTaskResumeConflict,
    ProductTaskResumeInvalidInput,
    ProductTaskResumePage,
    ProductTaskResumePageCursor,
    ProductTaskResumeReceipt,
    SQLiteProductTaskResumeStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
    sqlite_product_task_resumes,
)
from agent_harness.state.invocations import ProviderInvocationKey
from agent_harness.state.sqlite_product_task_resumes import _state_digest


def request_json(
    project_id: str = "project.one",
    task_id: str = "task.one",
    request_id: str = "request.one",
) -> bytes:
    return ProductTaskResumeRequest(
        project_id=project_id,
        task_id=task_id,
        client_request_id=request_id,
    ).canonical_request_json.encode("ascii")


def baseline(
    project_id: str = "project.one",
    task_id: str = "task.one",
    run_id: str = "run.one",
) -> ProductTaskResumeBaseline:
    scope = RunScope(project_id=project_id, task_id=task_id, run_id=run_id)
    attempt_id = "attempt.one"
    return ProductTaskResumeBaseline(
        task_revision=2,
        run_scope=scope,
        run_revision=3,
        attempts=(
            ProductTaskResumeAttemptBaseline(
                attempt_id=attempt_id,
                invocation_key=ProviderInvocationKey(
                    scope=scope,
                    attempt_id=attempt_id,
                    request_id="invocation.one",
                ),
                invocation_observation="ABSENT",
            ),
        ),
    )


def no_dispatch_event(
    event_id: str = "event.no-dispatch",
    *,
    project_id: str = "project.one",
    task_id: str = "task.one",
) -> ProductTaskResumeClaimEventDraft:
    return ProductTaskResumeClaimEventDraft(
        event_id=event_id,
        event_kind="NO_DISPATCH",
        recorded_at=datetime.now(UTC),
        outcome="VERIFIED_NOT_STARTED",
        task_revision=4,
        run_scope=RunScope(project_id=project_id, task_id=task_id, run_id="run.one"),
        run_revision=5,
        evidence_sha256="a" * 64,
    )


def delivered_event(event_id: str = "event.delivered") -> ProductTaskResumeClaimEventDraft:
    return ProductTaskResumeClaimEventDraft(
        event_id=event_id,
        event_kind="DELIVERED",
        recorded_at=datetime.now(UTC),
        outcome="FORWARD_VISIT",
        task_revision=6,
        run_scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
        run_revision=7,
        evidence_sha256="b" * 64,
    )


def recovery_event(
    event_id: str = "event.recovery",
    *,
    task_revision: int = 2,
) -> ProductTaskResumeClaimEventDraft:
    return ProductTaskResumeClaimEventDraft(
        event_id=event_id,
        event_kind="DELIVERED",
        recorded_at=datetime.now(UTC),
        outcome="RECOVERY_PARKED",
        task_revision=task_revision,
        run_scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
        run_revision=3,
        evidence_sha256="c" * 64,
    )


def admit(
    store: SQLiteProductTaskResumeStore,
    request_id: str = "request.one",
    claim_id: str = "claim.one",
) -> ProductTaskResumeClaim:
    return store.admit_claim(
        "project.one",
        "task.one",
        request_id,
        claim_id=claim_id,
        runtime_id="runtime.one",
        generation=1,
        baseline=baseline(),
    )


def test_store_is_existing_file_only_and_initialize_is_explicit(tmp_path: Path) -> None:
    path = tmp_path / "resumes.sqlite"
    with pytest.raises(StorageUnavailable):
        SQLiteProductTaskResumeStore(path)
    assert not path.exists()

    store = SQLiteProductTaskResumeStore.initialize(path)
    assert path.is_file()
    assert store.list_queued("project.one").through_sequence == 0


def test_initializer_refuses_foreign_or_unsupported_formats_without_repair(
    tmp_path: Path,
) -> None:
    foreign = tmp_path / "foreign.sqlite"
    foreign.write_bytes(b"foreign data")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductTaskResumeStore.initialize(foreign)
    assert foreign.read_bytes() == b"foreign data"

    wrong_version = tmp_path / "wrong-version.sqlite"
    database = sqlite3.connect(wrong_version)
    database.execute("PRAGMA application_id=1096111186")
    database.execute("PRAGMA user_version=9")
    database.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductTaskResumeStore.initialize(wrong_version)


def test_registration_replay_is_canonical_and_identity_is_task_scoped(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    first = store.register(request_json())
    replay = store.register(
        b'{ "client_request_id": "request.one", "task_id": "task.one", '
        b'"project_id": "project.one" }'
    )
    other_task = store.register(request_json(task_id="task.two"))

    assert replay == first
    assert store.get_by_identity("project.one", "task.one", "request.one") == first
    assert store.get_by_identity("project.one", "task.two", "request.one") == other_task
    assert other_task.receipt.sequence != first.receipt.sequence


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'{"project_id":"project.one","task_id":"task.one",'
        b'"client_request_id":"request.one","extra":"field"}',
        b'{"project_id":"Invalid ID","task_id":"task.one","client_request_id":"request.one"}',
    ],
)
def test_invalid_resume_request_is_not_accepted(tmp_path: Path, payload: bytes) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    with pytest.raises(ProductTaskResumeInvalidInput):
        store.register(payload)
    assert store.list_queued("project.one").items == ()


def test_queued_pages_pin_high_water_and_validate_scope(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    first = store.register(request_json(request_id="request.one"))
    store.register(request_json(request_id="request.two"))
    third = store.register(request_json(request_id="request.three"))
    page = store.list_queued("project.one", page_size=2)
    assert [item.receipt.sequence for item in page.items] == [1, 2]
    assert page.through_sequence == third.receipt.sequence
    assert page.next_cursor is not None

    claim = admit(store, "request.three", "claim.three")
    store.record_claim_event(
        "project.one", "task.one", "request.three", "claim.three", delivered_event()
    )
    fourth = store.register(request_json(request_id="request.four"))
    old_walk = store.list_queued("project.one", after=page.next_cursor)
    assert old_walk.items == ()
    assert old_walk.through_sequence == third.receipt.sequence

    current = store.list_queued("project.one")
    assert [item.receipt.sequence for item in current.items] == [1, 2, fourth.receipt.sequence]
    assert claim.latest_event_kind == "ADMITTED"
    with pytest.raises(ProductTaskResumeInvalidInput):
        store.list_queued(
            "project.two",
            after=ProductTaskResumePageCursor(
                project_id="project.one", after_sequence=0, through_sequence=first.receipt.sequence
            ),
        )
    with pytest.raises(ValidationError):
        ProductTaskResumePage.model_validate(
            {
                "project_id": "project.one",
                "items": (first, first),
                "through_sequence": 1,
            }
        )


def test_queued_cursor_advances_across_bounded_terminal_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_product_task_resumes, "_MAX_PAGE_SCAN", 2)
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    for request_id, claim_id, event_id in (
        ("request.one", "claim.one", "event.one"),
        ("request.two", "claim.two", "event.two"),
    ):
        store.register(request_json(request_id=request_id))
        store.record_recovery_delivery(
            "project.one",
            "task.one",
            request_id,
            claim_id=claim_id,
            runtime_id="runtime.one",
            generation=1,
            baseline=baseline(),
            event=recovery_event(event_id),
        )
    third = store.register(request_json(request_id="request.three"))

    first_page = store.list_queued("project.one", page_size=1)
    assert first_page.items == ()
    assert first_page.next_cursor is not None
    assert first_page.next_cursor.after_sequence == 2
    assert first_page.through_sequence == third.receipt.sequence
    second_page = store.list_queued("project.one", page_size=1, after=first_page.next_cursor)
    assert [item.request.client_request_id for item in second_page.items] == ["request.three"]
    assert second_page.next_cursor is None


def test_baseline_binds_each_attempt_to_its_exact_invocation_key() -> None:
    scope = RunScope(project_id="project.one", task_id="task.one", run_id="run.one")
    with pytest.raises(ValidationError, match="another Run"):
        ProductTaskResumeBaseline(
            task_revision=1,
            run_scope=scope,
            run_revision=1,
            attempts=(
                ProductTaskResumeAttemptBaseline(
                    attempt_id="attempt.one",
                    invocation_key=ProviderInvocationKey(
                        scope=RunScope(
                            project_id="project.one", task_id="task.one", run_id="run.other"
                        ),
                        attempt_id="attempt.one",
                        request_id="invocation.one",
                    ),
                    invocation_observation="ABSENT",
                ),
            ),
        )


def test_no_dispatch_keeps_request_queued_and_allows_a_new_claim(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    request = store.register(request_json())
    first = admit(store)
    no_dispatch = no_dispatch_event()
    settled_first = store.record_claim_event(
        "project.one", "task.one", "request.one", "claim.one", no_dispatch
    )

    assert settled_first.latest_event_kind == "NO_DISPATCH"
    current = store.get_by_identity("project.one", "task.one", "request.one")
    assert current is not None
    assert current.receipt.delivery_state == "QUEUED"
    assert (
        store.record_claim_event("project.one", "task.one", "request.one", "claim.one", no_dispatch)
        == settled_first
    )

    second = admit(store, claim_id="claim.two")
    assert second.sequence > first.sequence
    assert second.latest_event_kind == "ADMITTED"
    assert request.receipt.sequence == 1


def test_terminal_delivery_is_exactly_replayable_and_blocks_new_claim(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    store.register(request_json())
    admit(store)
    event = delivered_event()
    delivered = store.record_claim_event(
        "project.one", "task.one", "request.one", "claim.one", event
    )

    assert delivered.latest_event_kind == "DELIVERED"
    current = store.get_by_identity("project.one", "task.one", "request.one")
    assert current is not None
    assert current.receipt.delivery_state == "DELIVERED"
    assert (
        store.record_claim_event("project.one", "task.one", "request.one", "claim.one", event)
        == delivered
    )
    with pytest.raises(ProductTaskResumeConflict):
        admit(store, claim_id="claim.two")
    with pytest.raises(ProductTaskResumeConflict):
        store.record_claim_event(
            "project.one", "task.one", "request.one", "claim.one", delivered_event("event.other")
        )


def test_recovery_only_delivery_is_terminal_without_forward_admission(
    tmp_path: Path,
) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    store.register(request_json())
    baseline_value = baseline()
    event = recovery_event()
    parked = store.record_recovery_delivery(
        "project.one",
        "task.one",
        "request.one",
        claim_id="claim.recovery",
        runtime_id="runtime.one",
        generation=1,
        baseline=baseline_value,
        event=event,
    )

    assert len(parked.events) == 1
    assert parked.events[0].event_kind == "DELIVERED"
    assert parked.events[0].outcome == "RECOVERY_PARKED"
    current = store.get_by_identity("project.one", "task.one", "request.one")
    assert current is not None
    assert current.receipt.delivery_state == "DELIVERED"
    assert store.list_queued("project.one").items == ()
    assert (
        store.record_recovery_delivery(
            "project.one",
            "task.one",
            "request.one",
            claim_id="claim.recovery",
            runtime_id="runtime.one",
            generation=1,
            baseline=baseline_value,
            event=event,
        )
        == parked
    )
    with pytest.raises(ProductTaskResumeInvalidInput):
        store.record_recovery_delivery(
            "project.one",
            "task.one",
            "request.one",
            claim_id="claim.other",
            runtime_id="runtime.one",
            generation=1,
            baseline=baseline_value,
            event=recovery_event("event.wrong-revision", task_revision=9),
        )
    with pytest.raises(ProductTaskResumeConflict):
        admit(store, claim_id="claim.forward")


def test_unresolved_event_is_terminal_and_not_listed_as_queued(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    store.register(request_json())
    admit(store)
    event = ProductTaskResumeClaimEventDraft(
        event_id="event.unresolved",
        event_kind="UNRESOLVED",
        recorded_at=datetime.now(UTC),
        outcome="DISPATCH_AMBIGUOUS",
    )
    claim = store.record_claim_event("project.one", "task.one", "request.one", "claim.one", event)

    assert claim.latest_event_kind == "UNRESOLVED"
    current = store.get_by_identity("project.one", "task.one", "request.one")
    assert current is not None
    assert current.receipt.delivery_state == "UNRESOLVED"
    assert store.list_queued("project.one").items == ()
    with pytest.raises(ValidationError):
        ProductTaskResumeReceipt(
            project_id="project.one",
            task_id="task.one",
            client_request_id="request.one",
            sequence=1,
            request_sha256="a" * 64,
            recorded_at=datetime.now(UTC),
            delivery_state="DELIVERED",
        )


def test_claim_history_is_scoped_bounded_and_uses_high_water_cursor(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    store.register(request_json())
    admit(store)
    store.record_claim_event(
        "project.one", "task.one", "request.one", "claim.one", no_dispatch_event()
    )
    admit(store, claim_id="claim.two")
    page = store.list_claims("project.one", "task.one", "request.one", page_size=1)

    assert [item.sequence for item in page.items] == [1]
    assert page.through_sequence == 2
    assert page.next_cursor is not None
    second = store.list_claims("project.one", "task.one", "request.one", after=page.next_cursor)
    assert [item.claim_id for item in second.items] == ["claim.two"]
    with pytest.raises(ProductTaskResumeInvalidInput):
        store.list_claims(
            "project.one",
            "task.one",
            "request.one",
            after=ProductTaskResumeClaimPageCursor(
                project_id="project.other",
                task_id="task.one",
                client_request_id="request.one",
                after_sequence=0,
                through_sequence=2,
            ),
        )
    with pytest.raises(ValidationError):
        ProductTaskResumeClaimPage.model_validate(
            {
                "project_id": "project.one",
                "task_id": "task.one",
                "client_request_id": "request.one",
                "items": (second.items[0], page.items[0]),
                "through_sequence": 2,
            }
        )


def test_busy_database_is_classified_as_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path, timeout=0.01)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            store.register(request_json())
    finally:
        blocker.rollback()
        blocker.close()


def test_delivery_projection_corruption_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "resumes.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path)
    store.register(request_json())
    database = sqlite3.connect(path)
    database.execute("UPDATE deliveries SET state_sha256=?", ("0" * 64,))
    database.commit()
    database.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_identity("project.one", "task.one", "request.one")


def test_delivery_projection_cannot_hide_a_newer_claim(tmp_path: Path) -> None:
    path = tmp_path / "resumes.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path)
    store.register(request_json())
    admit(store)
    first = store.record_claim_event(
        "project.one", "task.one", "request.one", "claim.one", no_dispatch_event()
    )
    second = admit(store, claim_id="claim.two")

    database = sqlite3.connect(path)
    database.execute(
        "UPDATE deliveries SET latest_claim_sequence=?, latest_claim_event_sequence=?, "
        "state_sha256=? WHERE request_sequence=1",
        (
            first.sequence,
            first.events[-1].sequence,
            _state_digest(
                request_sequence=1,
                delivery_state="QUEUED",
                latest_claim_sequence=first.sequence,
                latest_claim_event_sequence=first.events[-1].sequence,
            ),
        ),
    )
    database.commit()
    database.close()

    assert second.sequence > first.sequence
    with pytest.raises(StorageCorruptionError):
        store.get_by_identity("project.one", "task.one", "request.one")


def test_corrupt_delivery_scope_cannot_hide_a_queued_request(tmp_path: Path) -> None:
    path = tmp_path / "resumes.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path)
    first = store.register(request_json(request_id="request.one"))
    store.register(request_json(request_id="request.two"))
    database = sqlite3.connect(path)
    database.execute(
        "UPDATE deliveries SET project_id='project.other' WHERE request_sequence=?",
        (first.receipt.sequence,),
    )
    database.commit()
    database.close()

    reopened = SQLiteProductTaskResumeStore(path)
    with pytest.raises(StorageCorruptionError):
        reopened.get_by_identity("project.one", "task.one", "request.one")
    with pytest.raises(StorageCorruptionError):
        reopened.list_queued("project.one")


def test_registration_race_converges_on_one_request(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite", timeout=1.0)
    payload = request_json()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(store.register, (payload, payload)))

    assert results[0] == results[1]
    assert results[0].receipt.sequence == 1
    assert store.list_queued("project.one").through_sequence == 1


@pytest.mark.parametrize(
    ("phase", "expected_exit", "accepted"),
    [
        ("register-before", 41, False),
        ("register-after", 42, True),
    ],
)
def test_process_exit_at_request_commit_boundary(
    tmp_path: Path, phase: str, expected_exit: int, accepted: bool
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    SQLiteProductTaskResumeStore.initialize(path)
    helper = Path(__file__).parents[1] / "product_task_resume_process.py"
    completed = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert completed.returncode == expected_exit, completed.stderr
    saved = SQLiteProductTaskResumeStore(path).get_by_identity(
        "project.one", "task.one", "request.one"
    )
    assert (saved is not None) is accepted


@pytest.mark.parametrize(
    ("phase", "expected_exit", "admitted"),
    [
        ("admit-before", 43, False),
        ("admit-after", 44, True),
    ],
)
def test_process_exit_at_claim_commit_boundary(
    tmp_path: Path, phase: str, expected_exit: int, admitted: bool
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path)
    store.register(request_json())
    helper = Path(__file__).parents[1] / "product_task_resume_process.py"
    completed = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert completed.returncode == expected_exit, completed.stderr
    recovered = SQLiteProductTaskResumeStore(path)
    claim = recovered.get_claim("project.one", "task.one", "request.one", "claim.one")
    assert (claim is not None) is admitted
    if admitted:
        assert claim is not None
        assert claim.latest_event_kind == "ADMITTED"
    else:
        request = recovered.get_by_identity("project.one", "task.one", "request.one")
        assert request is not None
        assert request.receipt.latest_claim_id is None


@pytest.mark.parametrize(
    ("phase", "expected_exit", "recorded"),
    [
        ("event-before", 45, False),
        ("event-after", 46, True),
    ],
)
def test_process_exit_atomically_records_claim_event_and_delivery_projection(
    tmp_path: Path, phase: str, expected_exit: int, recorded: bool
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    store = SQLiteProductTaskResumeStore.initialize(path)
    store.register(request_json())
    admit(store)
    helper = Path(__file__).parents[1] / "product_task_resume_process.py"
    completed = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert completed.returncode == expected_exit, completed.stderr
    recovered = SQLiteProductTaskResumeStore(path)
    claim = recovered.get_claim("project.one", "task.one", "request.one", "claim.one")
    assert claim is not None
    assert claim.latest_event_kind == ("NO_DISPATCH" if recorded else "ADMITTED")
    request = recovered.get_by_identity("project.one", "task.one", "request.one")
    assert request is not None
    assert request.receipt.delivery_state == "QUEUED"
    assert request.receipt.latest_claim_event_kind == claim.latest_event_kind
