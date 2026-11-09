"""Passive source-defined product Role definitions."""

from agent_harness.roles.developer import (
    DEVELOPER_APPROVED_SOURCE,
    DEVELOPER_REVISION,
    DEVELOPER_ROLE_ID,
    developer_role,
)
from agent_harness.roles.reviewer_tester import (
    REVIEWER_TESTER_APPROVED_SOURCE,
    REVIEWER_TESTER_REVISION,
    REVIEWER_TESTER_ROLE_ID,
    reviewer_tester_role,
)

__all__ = [
    "DEVELOPER_APPROVED_SOURCE",
    "DEVELOPER_REVISION",
    "DEVELOPER_ROLE_ID",
    "developer_role",
    "REVIEWER_TESTER_APPROVED_SOURCE",
    "REVIEWER_TESTER_REVISION",
    "REVIEWER_TESTER_ROLE_ID",
    "reviewer_tester_role",
]
