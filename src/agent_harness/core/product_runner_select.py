"""Agent selection and the quota gate of the PRODUCT runner (decision D8).

Candidates are the pinned Agents of one Role in priority order (lower `priority` value first,
then Agent id), deduplicated by account identity. Each one is checked against the live
restrictions of the product catalog and a fresh read-only observation; the first eligible one
wins. The pinned snapshot is never changed.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from datetime import datetime

from agent_harness.contracts import AccountProfile, AgentDefinition, ConfigurationSnapshot
from agent_harness.core.product_runner_types import (
    CandidateAdmission,
    NoEligibleAgent,
    QuotaObservationFailure,
    QuotaObserver,
    QuotaReading,
    Selection,
    is_eligible,
)
from agent_harness.state.product_catalog import CatalogProfile, ProductCatalog

logger = logging.getLogger(__name__)


def candidate_agents(
    snapshot: ConfigurationSnapshot, role_id: str, role_revision: int
) -> tuple[AgentDefinition, ...]:
    """Pinned Agents of the Role revision, lowest priority value first, then by Agent id."""
    items = [
        agent
        for agent in snapshot.agents
        if agent.role_id == role_id and agent.role_revision == role_revision
    ]
    return tuple(sorted(items, key=lambda agent: (agent.priority, agent.agent_id)))


def account_key(catalog: ProductCatalog, snapshot: ConfigurationSnapshot, profile_id: str) -> str:
    """Account identity of a profile: the catalog account hash, else the shared quota bucket,
    else the profile itself. Agents with one key share one quota bucket (never counted twice)."""
    record = catalog.get_profile(profile_id)
    if record is not None and record.account_id_sha256 is not None:
        return f"account:{record.account_id_sha256}"
    pinned = next((item for item in snapshot.profiles if item.profile_id == profile_id), None)
    if pinned is not None and pinned.shared_quota_id is not None:
        return f"bucket:{pinned.shared_quota_id}"
    return f"profile:{profile_id}"


def profile_matches_snapshot(
    catalog: ProductCatalog, profile_id: str, pinned_profile: AccountProfile
) -> bool:
    """Require the full live profile definition to match the immutable Task snapshot."""
    try:
        record = catalog.get_profile(profile_id)
        return type(record) is CatalogProfile and record.profile == pinned_profile
    except Exception:
        return False


async def select_agent(
    catalog: ProductCatalog,
    snapshot: ConfigurationSnapshot,
    observer: QuotaObserver,
    *,
    role_id: str,
    role_revision: int,
    exclude_profile_ids: Collection[str] = (),
    only_agent_id: str | None = None,
    hints: Collection[datetime] = (),
    attempted_profiles: set[str] | None = None,
    seen_accounts: set[str] | None = None,
    candidate_admission: CandidateAdmission | None = None,
) -> Selection | NoEligibleAgent | QuotaObservationFailure:
    """Pick the first eligible Agent, observing lazily in priority order.

    `exclude_profile_ids` (and every profile sharing their account) are skipped for this round,
    for example a profile whose Attempt just failed on quota or never started. `only_agent_id`
    restricts the candidates to one Agent. `hints` seeds the earliest-reset search with hints the
    caller already holds. The observation of a candidate is skipped when the catalog does not
    permit an Attempt for it, and the restrictions are read once more after the observation.
    `candidate_admission` may refuse a candidate by raising; it runs before the observation.
    """
    excluded_accounts = {account_key(catalog, snapshot, item) for item in exclude_profile_ids}
    pinned_profiles = {profile.profile_id: profile for profile in snapshot.profiles}
    attempted = set() if attempted_profiles is None else attempted_profiles
    seen = set(excluded_accounts) if seen_accounts is None else seen_accounts
    seen.update(excluded_accounts)
    reset_hints: list[datetime] = list(hints)
    considered: list[str] = []
    observation_failed = False
    for agent in candidate_agents(snapshot, role_id, role_revision):
        if only_agent_id is not None and agent.agent_id != only_agent_id:
            continue
        if agent.profile_id in exclude_profile_ids:
            continue
        profile = pinned_profiles.get(agent.profile_id)
        if (
            profile is None
            or profile.credential_ref is not None
            or not profile_matches_snapshot(catalog, agent.profile_id, profile)
        ):
            continue
        key = account_key(catalog, snapshot, agent.profile_id)
        if agent.profile_id in attempted or key in seen:
            continue
        if not await agent_permits(catalog, agent, role_id, role_revision):
            continue
        if not profile_matches_snapshot(catalog, agent.profile_id, profile):
            continue
        if candidate_admission is not None:
            candidate_admission(snapshot, agent, profile)
        # Remember known identities before observing so failures and unusable values are
        # still one observation per profile/account in this selection round.
        attempted.add(agent.profile_id)
        seen.add(key)
        reading = await observe_quota(observer, agent.profile_id)
        considered.append(agent.agent_id)
        if isinstance(reading, QuotaObservationFailure):
            observation_failed = True
            if reading.account_id_sha256 is not None:
                seen.add(f"account:{reading.account_id_sha256}")
            continue
        catalog_record = catalog.get_profile(agent.profile_id)
        catalog_hash = None if catalog_record is None else catalog_record.account_id_sha256
        if (
            catalog_hash is not None
            and reading.account_id_sha256 is not None
            and reading.account_id_sha256 != catalog_hash
        ):
            # The profile now holds another account than the catalog recorded.
            logger.warning("observed account differs from the catalog account hash")
            continue
        if reading.account_id_sha256 is not None:
            observed_key = f"account:{reading.account_id_sha256}"
            if observed_key in excluded_accounts or (observed_key in seen and observed_key != key):
                continue
            seen.add(observed_key)
        if not is_eligible(reading):
            reset = reading.observation.reset_at
            if reset is not None:
                reset_hints.append(reset)
            continue
        if not await agent_permits(catalog, agent, role_id, role_revision):
            continue
        if not profile_matches_snapshot(catalog, agent.profile_id, profile):
            continue
        return Selection(agent=agent, reading=reading)
    if observation_failed:
        return QuotaObservationFailure()
    return NoEligibleAgent(
        reset_hint=min(reset_hints) if reset_hints else None, considered=tuple(considered)
    )


async def agent_permits(
    catalog: ProductCatalog, agent: AgentDefinition, role_id: str, role_revision: int
) -> bool:
    """Live restrictions are re-read from the catalog; the pinned snapshot is not consulted."""
    restrictions = await asyncio.to_thread(
        catalog.get_live_restrictions, role_id, role_revision, agent.profile_id
    )
    return bool(restrictions.permits_attempt)


async def observe_quota(
    observer: QuotaObserver, profile_id: str
) -> QuotaReading | QuotaObservationFailure:
    try:
        reading = await observer(profile_id)
    except Exception as error:
        logger.warning("quota observation failed (%s)", type(error).__name__)
        return QuotaObservationFailure()
    if not isinstance(reading, QuotaReading):
        logger.warning("quota observer returned an unusable value")
        return QuotaObservationFailure()
    if reading.observation.availability == "UNKNOWN" or reading.observation.billing == "UNKNOWN":
        logger.warning("quota observation is unresolved")
        return QuotaObservationFailure(account_id_sha256=reading.account_id_sha256)
    return reading


__all__ = ["account_key", "agent_permits", "candidate_agents", "observe_quota", "select_agent"]
