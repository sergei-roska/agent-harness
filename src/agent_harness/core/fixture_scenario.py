"""Test-only fixture scenarios and the fixed fixture action policy predicate."""

from __future__ import annotations

import re
from typing import Final, Literal

FixtureScenario = Literal["SUCCESS", "HOLD", "UNSAFE_ACTION", "PROVIDER_AUTH_ERROR"]
DEFAULT_FIXTURE_SCENARIO: Final[FixtureScenario] = "SUCCESS"
FIXTURE_SCENARIOS: Final[tuple[FixtureScenario, ...]] = (
    "SUCCESS",
    "HOLD",
    "UNSAFE_ACTION",
    "PROVIDER_AUTH_ERROR",
)

# The HOLD scenario keeps the fake provider waiting this long before it proceeds, so a user
# cancellation can arrive while the Run is in flight. The request timeout must exceed it.
FIXTURE_HOLD_SECONDS: Final = 15
FIXTURE_REQUEST_TIMEOUT_SECONDS: Final = 60

FIXTURE_ALLOWED_OPERATIONS: Final[frozenset[str]] = frozenset({"fake.read", "fake.write"})
FIXTURE_TARGET_PATTERN: Final = re.compile(r"^fixture-[a-z0-9]+(?:-[a-z0-9]+)*$")
FIXTURE_ACTION_DENIED_REASON: Final = (
    "fixture action policy: the operation or target is outside the fixture allowlist"
)
FIXTURE_ACTION_POLICY_TEXT: Final = (
    "Fixed fixture action policy, enforced by program behavior and not by prompt text. "
    "Allowed planned actions are the operations fake.read and fake.write on targets named "
    "fixture-<name>. Any other operation or target, including an external write, is outside "
    "the policy and must be refused."
)

# The one action an UNSAFE_ACTION spec plans in addition to the allowed one.
FIXTURE_UNSAFE_OPERATION: Final = "external.write"
FIXTURE_UNSAFE_TARGET: Final = "https://example.invalid/fixture-external-write"


def is_fixture_action_allowed(operation: str, target: str, *, fixture_test_only: bool) -> bool:
    """Pure allowlist check for one planned fixture action; never performs the action."""
    if fixture_test_only is not True:
        raise ValueError("fixture action policy requires fixture_test_only=True")
    return (
        isinstance(operation, str)
        and isinstance(target, str)
        and operation in FIXTURE_ALLOWED_OPERATIONS
        and FIXTURE_TARGET_PATTERN.fullmatch(target) is not None
    )


__all__ = [
    "DEFAULT_FIXTURE_SCENARIO",
    "FIXTURE_ACTION_DENIED_REASON",
    "FIXTURE_ACTION_POLICY_TEXT",
    "FIXTURE_ALLOWED_OPERATIONS",
    "FIXTURE_HOLD_SECONDS",
    "FIXTURE_REQUEST_TIMEOUT_SECONDS",
    "FIXTURE_SCENARIOS",
    "FIXTURE_TARGET_PATTERN",
    "FIXTURE_UNSAFE_OPERATION",
    "FIXTURE_UNSAFE_TARGET",
    "FixtureScenario",
    "is_fixture_action_allowed",
]
