from collections.abc import Mapping, Set
from random import Random

from schemas import RecommendedRestaurant, ScoredRestaurant
from services.chain_brands import is_major_chain

EXPLOITATION_COUNT = 6
EXPLORATION_COUNT = 4
EXPOSURE_PENALTY = 2
MAJOR_CHAIN_PENALTY = 15
MAJOR_CHAIN_LIMIT = 1
RANDOM_EXPLORATION = "random_exploration"


def _recommendation(
    candidate: ScoredRestaurant, is_exploration: bool
) -> RecommendedRestaurant:
    data = candidate.model_dump()
    if is_exploration:
        data["reasons"].append(RANDOM_EXPLORATION)
    return RecommendedRestaurant(**data, is_exploration=is_exploration)


def select_recommendations(
    candidates: list[ScoredRestaurant],
    rng: Random | None = None,
    *,
    session_exposure_counts: Mapping[str, int] | None = None,
    session_last_exposure_rounds: Mapping[str, int] | None = None,
    chain_exempt_ids: Set[str] = frozenset(),
    chain_penalty: int = MAJOR_CHAIN_PENALTY,
    chain_limit: int = MAJOR_CHAIN_LIMIT,
) -> list[RecommendedRestaurant]:
    """Rank high scores first and sample exploration slots from the remainder."""
    if len({candidate.restaurant.id for candidate in candidates}) != len(candidates):
        raise ValueError("duplicate restaurant IDs in recommendation candidates")

    if rng is None:
        rng = Random()
    ranked = candidates.copy()
    rng.shuffle(ranked)
    exposures = session_exposure_counts or {}
    restricted = {candidate.restaurant.id for candidate in candidates
                  if candidate.restaurant.id not in chain_exempt_ids
                  and is_major_chain(candidate.restaurant.name)}
    ranked.sort(
        key=lambda candidate: candidate.score - EXPOSURE_PENALTY * exposures.get(
            candidate.restaurant.id, 0,
        ) - chain_penalty * (candidate.restaurant.id in restricted),
        reverse=True,
    )

    # Unseen candidates come first, followed by exposures from oldest to newest.
    # Counts-only clients can still use the original exposure penalty.
    recency = {}
    if session_last_exposure_rounds:
        recency = {identity: 1 for identity, count in exposures.items() if count}
        recency.update({identity: round_number + 1
                        for identity, round_number in session_last_exposure_rounds.items()})
        ranked.sort(key=lambda candidate: recency.get(candidate.restaurant.id, 0))

    deck_size = min(EXPLOITATION_COUNT + EXPLORATION_COUNT, len(ranked))
    allowance = max(chain_limit, deck_size - (len(ranked) - len(restricted)))
    exploitation, remaining = [], []
    for candidate in ranked:
        limited = candidate.restaurant.id in restricted
        if len(exploitation) == EXPLOITATION_COUNT or (limited and allowance == 0):
            remaining.append(candidate)
            continue
        exploitation.append(candidate)
        allowance -= limited

    slots = deck_size - len(exploitation)
    restricted_remaining = sum(candidate.restaurant.id in restricted for candidate in remaining)
    if not recency and allowance >= min(slots, restricted_remaining):
        exploration = rng.sample(remaining, slots)
    else:
        exploration = _sample_exploration(remaining, slots, allowance, restricted, recency, rng)
    return [
        *[_recommendation(candidate, False) for candidate in exploitation],
        *[_recommendation(candidate, True) for candidate in exploration],
    ]


def _sample_exploration(
    remaining: list[ScoredRestaurant], slots: int, allowance: int, restricted: set[str],
    recency: Mapping[str, int], rng: Random,
) -> list[ScoredRestaurant]:
    exploration = []
    for _ in range(slots):
        # Remaining candidates keep their recency order from exploitation.
        eligible = [candidate for candidate in remaining
                    if allowance or candidate.restaurant.id not in restricted]
        tier = recency.get(eligible[0].restaurant.id, 0)
        pool = [candidate for candidate in eligible if recency.get(candidate.restaurant.id, 0) == tier]
        candidate = rng.choice(pool)
        remaining.remove(candidate)
        exploration.append(candidate)
        allowance -= candidate.restaurant.id in restricted
    return exploration
