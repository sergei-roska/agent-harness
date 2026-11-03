from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from agent_harness.control_plane.fixture_status import (
    STATUS_CATEGORIES,
    ObservationReport,
    SubmissionFacts,
    project_submission_status,
)

BASE = SubmissionFacts(
    intent="OK",
    intent_generation=None,
    runtime="OK",
    active_generation=None,
    cancellation="NONE",
    reports=(),
    reports_read="OK",
    task="NOT_READ",
    closure_state=None,
)


def facts(**changes: Any) -> SubmissionFacts:
    return dataclasses.replace(BASE, **changes)


def parked(status: str, support: str | None) -> ObservationReport:
    return ObservationReport(claimed_status=status, audited_support=support)  # type: ignore[arg-type]


def test_queued_without_intent_or_cancellation() -> None:
    result = project_submission_status(facts())

    assert result.status == "QUEUED"
    assert result.cancellation is None
    assert result.verified is True


def test_cancellation_without_intent_is_not_dispatched() -> None:
    result = project_submission_status(facts(cancellation="REQUESTED"))

    assert result.status == "NOT_DISPATCHED"
    assert result.cancellation == "NOT_DISPATCHED"


def test_unavailable_cancellation_facility_is_treated_as_no_request() -> None:
    assert project_submission_status(facts(cancellation="UNAVAILABLE")).status == "QUEUED"


@pytest.mark.parametrize("read", ["BUSY", "UNKNOWN"])
def test_failed_cancellation_read_without_intent_is_busy_or_unknown(read: str) -> None:
    result = project_submission_status(facts(cancellation=read))

    assert result.status == read
    assert result.verified is False


@pytest.mark.parametrize("read", ["BUSY", "UNKNOWN"])
def test_failed_intent_read_is_busy_or_unknown_never_queued(read: str) -> None:
    result = project_submission_status(facts(intent=read))

    assert result.status == read


def test_intent_of_the_active_generation_without_closure_is_dispatched() -> None:
    result = project_submission_status(facts(intent_generation=2, active_generation=2))

    assert result.status == "DISPATCHED"
    assert result.cancellation is None


def test_cancel_request_on_a_dispatched_submission_is_requested() -> None:
    result = project_submission_status(
        facts(intent_generation=2, active_generation=2, cancellation="REQUESTED")
    )

    assert result.status == "DISPATCHED"
    assert result.cancellation == "REQUESTED"


def test_unaudited_closed_report_alone_is_never_a_verified_closure() -> None:
    report = ObservationReport(claimed_status="CLOSED", claimed_task_state="COMPLETED")

    result = project_submission_status(
        facts(intent_generation=1, active_generation=1, reports=(report,))
    )

    assert result.status == "DISPATCHED"


def test_closed_report_of_an_earlier_generation_without_verification_is_unknown() -> None:
    report = ObservationReport(claimed_status="CLOSED", claimed_task_state="COMPLETED")

    result = project_submission_status(
        facts(intent_generation=1, active_generation=None, reports=(report,))
    )

    assert result.status == "UNKNOWN"
    assert result.verified is False


@pytest.mark.parametrize("state", ["COMPLETED", "FAILED", "CANCELLED"])
def test_verified_closure_decides_the_terminal_status_in_any_generation(state: str) -> None:
    for active in (None, 1):
        result = project_submission_status(
            facts(intent_generation=1, active_generation=active, task="OK", closure_state=state)
        )

        assert result.status == state
        assert result.verified is True
        assert result.cancellation is None


def test_cancellation_outcomes_follow_the_closure() -> None:
    cancelled = project_submission_status(
        facts(
            intent_generation=1,
            task="OK",
            closure_state="CANCELLED",
            cancellation="REQUESTED",
        )
    )
    finished_first = project_submission_status(
        facts(
            intent_generation=1,
            task="OK",
            closure_state="COMPLETED",
            cancellation="REQUESTED",
        )
    )
    failed_first = project_submission_status(
        facts(
            intent_generation=1,
            task="OK",
            closure_state="FAILED",
            cancellation="REQUESTED",
        )
    )

    assert cancelled.cancellation == "CANCELLED"
    assert finished_first.cancellation == "FINISHED_FIRST"
    assert failed_first.cancellation == "FINISHED_FIRST"


@pytest.mark.parametrize("claimed", ["WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH"])
def test_audited_parked_report_is_unresolved_even_in_the_active_generation(claimed: str) -> None:
    result = project_submission_status(
        facts(
            intent_generation=1,
            active_generation=1,
            reports=(parked(claimed, "SCOPED_REVISIONS"),),
            cancellation="REQUESTED",
        )
    )

    assert result.status == "UNRESOLVED"
    assert result.cancellation == "UNRESOLVED"


@pytest.mark.parametrize("claimed", ["WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH"])
def test_unaudited_parked_report_is_only_a_report_in_the_active_generation(claimed: str) -> None:
    result = project_submission_status(
        facts(intent_generation=1, active_generation=1, reports=(parked(claimed, None),))
    )

    assert result.status == "DISPATCHED"


def test_intent_of_an_earlier_generation_without_closure_is_unresolved() -> None:
    for active in (None, 2):
        result = project_submission_status(
            facts(intent_generation=1, active_generation=active, task="OK")
        )

        assert result.status == "UNRESOLVED"
        assert result.verified is True


def test_unresolved_cancellation_outcome_for_an_earlier_generation() -> None:
    result = project_submission_status(
        facts(intent_generation=1, active_generation=None, task="OK", cancellation="REQUESTED")
    )

    assert result.status == "UNRESOLVED"
    assert result.cancellation == "UNRESOLVED"


@pytest.mark.parametrize("read", ["BUSY", "UNKNOWN"])
def test_failed_runtime_read_without_closure_is_busy_or_unknown(read: str) -> None:
    result = project_submission_status(facts(intent_generation=1, runtime=read))

    assert result.status == read


@pytest.mark.parametrize("read", ["BUSY", "UNKNOWN"])
def test_failed_task_read_for_an_earlier_generation_is_busy_or_unknown(read: str) -> None:
    result = project_submission_status(
        facts(intent_generation=1, active_generation=None, task=read)
    )

    assert result.status == read


def test_failed_task_read_in_the_active_generation_keeps_dispatched() -> None:
    result = project_submission_status(facts(intent_generation=1, active_generation=1, task="BUSY"))

    assert result.status == "DISPATCHED"


def test_every_category_is_producible() -> None:
    produced = {
        project_submission_status(facts()).status,
        project_submission_status(facts(cancellation="REQUESTED")).status,
        project_submission_status(facts(intent_generation=1, active_generation=1)).status,
        *(
            project_submission_status(
                facts(intent_generation=1, task="OK", closure_state=state)
            ).status
            for state in ("COMPLETED", "FAILED", "CANCELLED")
        ),
        project_submission_status(facts(intent_generation=1, task="OK")).status,
        project_submission_status(facts(intent="BUSY")).status,
        project_submission_status(facts(intent="UNKNOWN")).status,
    }

    assert produced == set(STATUS_CATEGORIES)


def test_requested_without_intent_and_an_active_owner_is_queued_requested_and_unverified() -> None:
    result = project_submission_status(facts(cancellation="REQUESTED", active_generation=1))

    assert result.status == "QUEUED"
    assert result.cancellation == "REQUESTED"
    assert result.verified is False


@pytest.mark.parametrize("read", ["BUSY", "UNKNOWN"])
def test_requested_without_intent_and_an_unread_runtime_is_queued_requested_and_unverified(
    read: str,
) -> None:
    result = project_submission_status(facts(cancellation="REQUESTED", runtime=read))

    assert result.status == "QUEUED"
    assert result.cancellation == "REQUESTED"
    assert result.verified is False


def test_requested_without_intent_and_no_active_owner_is_final_not_dispatched() -> None:
    result = project_submission_status(facts(cancellation="REQUESTED", active_generation=None))

    assert result.status == "NOT_DISPATCHED"
    assert result.cancellation == "NOT_DISPATCHED"
    assert result.verified is True


@pytest.mark.parametrize(
    ("owner_state", "process", "lock", "expected"),
    [
        (None, None, "AVAILABLE", "NONE"),
        ("STOPPED", "ABSENT", "AVAILABLE", "ENDED"),
        ("FAILED", "UNKNOWN", "UNKNOWN", "ENDED"),
        ("RUNNING", "MATCH", "AVAILABLE", "PRESENT"),
        ("RUNNING", "MATCH", "CONTENDED", "PRESENT"),
        ("STARTING", "MATCH", "NOT_PROBED", "PRESENT"),
        ("RUNNING", "ABSENT", "AVAILABLE", "LOST"),
        ("STARTING", "ABSENT", "AVAILABLE", "LOST"),
        ("STOPPING", "ABSENT", "AVAILABLE", "LOST"),
        ("RUNNING", "DIFFERENT_IDENTITY", "AVAILABLE", "LOST"),
        # A held or unreadable lock may be a candidate launching: never lost.
        ("RUNNING", "ABSENT", "CONTENDED", "UNKNOWN"),
        ("RUNNING", "ABSENT", "UNKNOWN", "UNKNOWN"),
        ("RUNNING", "ABSENT", "NOT_PROBED", "UNKNOWN"),
        ("RUNNING", "ABSENT", "MISSING", "UNKNOWN"),
        ("RUNNING", "ABSENT", None, "UNKNOWN"),
        # An unread or UNKNOWN process never enables recovery.
        ("RUNNING", "UNKNOWN", "AVAILABLE", "UNKNOWN"),
        ("RUNNING", None, "AVAILABLE", "UNKNOWN"),
        ("RUNNING", None, "NOT_PROBED", "UNKNOWN"),
    ],
)
def test_owner_condition_is_lost_only_for_an_absent_process_with_an_available_lock(
    owner_state: str | None, process: str | None, lock: str | None, expected: str
) -> None:
    from agent_harness.control_plane.fixture_status import project_owner_condition

    assert project_owner_condition(owner_state, process, lock) == expected
