"""Pure truthful status projection for fixture submissions from already collected facts.

The projection performs no I/O. A caller collects facts from durable stores, labels each read as
OK, BUSY or UNKNOWN, and this function decides the category. Observation reports are caller
claims: only an audited report or a journal-verified Task closure can support a stronger label.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

ReadState = Literal["OK", "BUSY", "UNKNOWN"]
TaskReadState = Literal["OK", "BUSY", "UNKNOWN", "NOT_READ"]
CancellationFact = Literal["UNAVAILABLE", "NONE", "REQUESTED", "BUSY", "UNKNOWN"]
TerminalState = Literal["COMPLETED", "FAILED", "CANCELLED"]
ReportStatus = Literal["CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"]
ReportSupport = Literal["JOURNAL_CLOSURE", "SCOPED_REVISIONS", "CALLER_REPORT_ONLY"]
SubmissionStatus = Literal[
    "QUEUED",
    "NOT_DISPATCHED",
    "DISPATCHED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "UNRESOLVED",
    "BUSY",
    "UNKNOWN",
]
OwnerCondition = Literal["NONE", "PRESENT", "LOST", "UNKNOWN", "ENDED"]
CancellationOutcome = Literal[
    "REQUESTED", "NOT_DISPATCHED", "CANCELLED", "FINISHED_FIRST", "UNRESOLVED"
]

STATUS_CATEGORIES: Final[tuple[SubmissionStatus, ...]] = (
    "QUEUED",
    "NOT_DISPATCHED",
    "DISPATCHED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "UNRESOLVED",
    "BUSY",
    "UNKNOWN",
)


@dataclass(frozen=True)
class ObservationReport:
    """One retained caller report about a visit; `audited_support` is None when not audited."""

    claimed_status: ReportStatus
    claimed_task_state: TerminalState | None = None
    audited_support: ReportSupport | None = None
    audit_failed: bool = False


@dataclass(frozen=True)
class SubmissionFacts:
    """Everything the projection may use; every read carries its own OK/BUSY/UNKNOWN label."""

    intent: ReadState
    intent_generation: int | None
    runtime: ReadState
    active_generation: int | None
    cancellation: CancellationFact
    reports: tuple[ObservationReport, ...]
    reports_read: ReadState
    task: TaskReadState
    closure_state: TerminalState | None


@dataclass(frozen=True)
class StatusProjection:
    status: SubmissionStatus
    cancellation: CancellationOutcome | None
    basis: str
    verified: bool


_ACTIVE_OWNER_STATES: Final = ("STARTING", "RUNNING", "STOPPING")
_PARKED_REPORTS: Final = ("WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH")


def project_submission_status(facts: SubmissionFacts) -> StatusProjection:
    """Classify one submission; a failed needed read yields BUSY or UNKNOWN, never a state."""
    requested = facts.cancellation == "REQUESTED"

    if facts.intent != "OK":
        return _failed(facts.intent, "the dispatch intent could not be read", False)

    if facts.intent_generation is None:
        if facts.cancellation in ("BUSY", "UNKNOWN"):
            return _failed(
                facts.cancellation,
                "the cancellation request could not be read",
                False,
            )
        if requested:
            if facts.runtime == "OK" and facts.active_generation is None:
                # Final only because the facts were read in the order cancellation, Runtime,
                # intent: no owner was active after the request committed, and every later owner
                # reads the request before it can mint an intent (F1 pre-mint check).
                return StatusProjection(
                    "NOT_DISPATCHED",
                    "NOT_DISPATCHED",
                    "cancellation was requested and no dispatch intent exists",
                    True,
                )
            return StatusProjection(
                "QUEUED",
                "REQUESTED",
                "cancellation was requested; an active or unread owner may still register an "
                "intent that the pre-visit poll then handles",
                False,
            )
        return StatusProjection("QUEUED", None, "no dispatch intent exists", True)

    if facts.closure_state is not None:
        return StatusProjection(
            facts.closure_state,
            _cancellation_for(requested, facts.closure_state),
            "journal-verified Task closure",
            True,
        )

    if facts.runtime != "OK":
        return _failed(facts.runtime, "the Runtime control state could not be read", False)

    if any(
        report.claimed_status in _PARKED_REPORTS and report.audited_support == "SCOPED_REVISIONS"
        for report in facts.reports
    ):
        return StatusProjection(
            "UNRESOLVED",
            "UNRESOLVED" if requested else None,
            "an audited observation parked the original without closure",
            True,
        )

    if facts.intent_generation == facts.active_generation:
        return StatusProjection(
            "DISPATCHED",
            "REQUESTED" if requested else None,
            "intent of the current owner generation without a verified closure",
            True,
        )

    if facts.task in ("BUSY", "UNKNOWN"):
        return _failed(
            facts.task,
            "the Task facts needed to settle an earlier generation could not be read",
            False,
        )
    if facts.task == "NOT_READ":
        return _failed("UNKNOWN", "Task closure was not verified for an earlier generation", False)
    return StatusProjection(
        "UNRESOLVED",
        "UNRESOLVED" if requested else None,
        "intent of an earlier owner generation without journal closure",
        True,
    )


def project_owner_condition(
    owner_state: str | None, process: str | None, lock: str | None
) -> OwnerCondition:
    """Derive what the control head cannot say: whether an active owner is actually present.

    The head state is retained data and can stay STARTING, RUNNING or STOPPING after the owner
    process died. LOST needs both observations: the recorded process is ABSENT (or its PID now
    belongs to another process) and the owner lock is AVAILABLE. This mirrors the restart rule
    that START proceeds only for an ABSENT or DIFFERENT_IDENTITY previous process and refuses a
    MATCH or UNKNOWN one. Any unread or ambiguous observation is UNKNOWN and never LOST.
    """
    if owner_state is None:
        return "NONE"
    if owner_state not in _ACTIVE_OWNER_STATES:
        return "ENDED"
    if process == "MATCH":
        return "PRESENT"
    if process in ("ABSENT", "DIFFERENT_IDENTITY") and lock == "AVAILABLE":
        return "LOST"
    return "UNKNOWN"


def _cancellation_for(requested: bool, state: TerminalState) -> CancellationOutcome | None:
    if not requested:
        return None
    if state == "CANCELLED":
        return "CANCELLED"
    return "FINISHED_FIRST"


def _failed(state: str, basis: str, verified: bool) -> StatusProjection:
    status: SubmissionStatus = "BUSY" if state == "BUSY" else "UNKNOWN"
    return StatusProjection(status, None, basis, verified)


__all__ = [
    "STATUS_CATEGORIES",
    "CancellationFact",
    "CancellationOutcome",
    "ObservationReport",
    "OwnerCondition",
    "ReadState",
    "ReportStatus",
    "ReportSupport",
    "StatusProjection",
    "SubmissionFacts",
    "SubmissionStatus",
    "TaskReadState",
    "TerminalState",
    "project_owner_condition",
    "project_submission_status",
]
