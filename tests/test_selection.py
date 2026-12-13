import random

import pytest

from schemas import Restaurant, ScoreBreakdown, ScoredRestaurant
from services.selection import select_recommendations


def candidates_with_scores(scores: list[float]) -> list[ScoredRestaurant]:
    return [
        ScoredRestaurant(
            restaurant=Restaurant(
                id=str(index), name=str(index), cuisines=[], latitude=25, longitude=121
            ),
            distance_meters=150,
            walking_minutes=2,
            score=score,
            score_breakdown=ScoreBreakdown(
                preference_score=score,
                swipe_score=0,
                rating_score=0,
                recent_meal_score=0,
                total_score=score,
            ),
            reasons=["matches_preferred_cuisine"],
            warnings=["open_status_unknown"],
        )
        for index, score in enumerate(scores)
    ]


@pytest.mark.parametrize(
    ("count", "exploitation", "exploration"),
    [(22, 6, 4), (10, 6, 4), (9, 6, 3), (8, 6, 2), (5, 5, 0), (0, 0, 0)],
)
def test_selection_counts(count, exploitation, exploration):
    candidates = candidates_with_scores(list(range(count)))
    result = select_recommendations(candidates, random.Random(42))

    assert [item.is_exploration for item in result] == (
        [False] * exploitation + [True] * exploration
    )
    assert [item.score for item in result[:exploitation]] == list(
        range(count - 1, count - exploitation - 1, -1)
    )
    ids = {item.restaurant.id for item in result}
    assert len(ids) == len(result)
    assert {item.restaurant.id for item in result[exploitation:]} <= {
        item.restaurant.id for item in candidates[: count - exploitation]
    }


def test_duplicate_restaurant_ids_are_rejected():
    candidates = candidates_with_scores([2, 1])
    with pytest.raises(ValueError, match="duplicate restaurant IDs"):
        select_recommendations([*candidates, candidates[0]])


def test_selection_preserves_all_scored_fields_and_inputs():
    candidates = candidates_with_scores(list(range(1, 12)))
    original = [item.model_dump() for item in candidates]
    by_id = {item["restaurant"]["id"]: item for item in original}

    for item in select_recommendations(candidates, random.Random(42)):
        expected = by_id[item.restaurant.id].copy()
        if item.is_exploration:
            expected["reasons"] = [*expected["reasons"], "random_exploration"]
        assert item.model_dump(exclude={"is_exploration"}) == expected

    assert [item.model_dump() for item in candidates] == original


def test_seed_reproduces_tie_order_and_exploration():
    candidates = candidates_with_scores([0] * 10 + [1, 1, 2])
    result = select_recommendations(candidates, random.Random(42))
    assert result == select_recommendations(candidates, random.Random(42))
    assert [item.score for item in result[:6]] == [2, 1, 1, 0, 0, 0]
    assert [item.restaurant.id for item in result[:3]] == ["12", "11", "10"]


def test_selection_does_not_change_global_random_state():
    candidates = candidates_with_scores([1] * 12)
    state = random.getstate()
    select_recommendations(candidates)
    select_recommendations(candidates, random.Random(42))
    assert random.getstate() == state


def test_exposure_penalty_changes_only_selection_order():
    candidates = candidates_with_scores(list(range(12)))
    exposures = {"11": 5, "unknown": 100}
    result = select_recommendations(candidates, random.Random(42), session_exposure_counts=exposures)
    assert [item.restaurant.id for item in result[:6]] == ["10", "9", "8", "7", "6", "5"]
    assert [item.is_exploration for item in result] == [False] * 6 + [True] * 4
    for item in result:
        scored = candidates[int(item.restaurant.id)]
        assert item.score == scored.score
        assert item.score_breakdown == scored.score_breakdown
        assert item.warnings == scored.warnings
    assert exposures == {"11": 5, "unknown": 100}


def test_exposure_penalty_keeps_all_candidates_when_pool_is_small():
    candidates = candidates_with_scores([1, 2])
    result = select_recommendations(
        candidates, random.Random(42), session_exposure_counts={"1": 1_000_000},
    )
    assert [(item.restaurant.id, item.score, item.is_exploration) for item in result] == [
        ("0", 1, False), ("1", 2, False),
    ]


@pytest.mark.parametrize("name", [
    "麥當勞台北公館店", "McDonald’s (台大店)", "MOS Burger - Changxing",
    "肯德基", "Burger King 敦南店", "星巴克長興門市", "Starbucks Coffee NTU",
])
def test_recognizes_major_chain_alias_and_branch(name):
    from services.chain_brands import is_major_chain

    assert is_major_chain(name)


@pytest.mark.parametrize("name", ["摩斯密碼咖啡", "Subway Station", "星巴克風味咖啡店", "八方雲集", "麥味登"])
def test_unlisted_brands_and_similar_names_are_unrestricted(name):
    from services.chain_brands import is_major_chain

    assert not is_major_chain(name)


def chain_candidates(local_count):
    rows = candidates_with_scores([25, 24, 23, *([12] * local_count)])
    for item, name in zip(rows, ("麥當勞", "摩斯漢堡", "肯德基")):
        item.restaurant.name = name
    return rows


def test_chain_penalty_stacks_with_exposure_without_changing_scores():
    rows = chain_candidates(9)
    base = select_recommendations(rows, random.Random(42), chain_penalty=0)
    assert base[0].restaurant.id == "0"
    ranked = select_recommendations(rows, random.Random(42), session_exposure_counts={"3": 3})
    assert ranked[0].score == 12
    assert "3" not in {item.restaurant.id for item in ranked[:6]}
    for item in ranked:
        assert item.score_breakdown == rows[int(item.restaurant.id)].score_breakdown


@pytest.mark.parametrize("local_count,expected_chains", [(12, 1), (9, 1), (7, 3), (6, 3)])
def test_shared_chain_limit_across_exploitation_and_exploration(local_count, expected_chains):
    rows = chain_candidates(local_count)
    for seed in range(8):
        selected = select_recommendations(rows, random.Random(seed), chain_penalty=0)
        assert sum(int(item.restaurant.id) < 3 for item in selected) == expected_chains
        assert len({item.restaurant.id for item in selected}) == min(10, len(rows))
        assert sum(not item.is_exploration for item in selected) == min(6, len(rows))


def test_exempt_favorites_ignore_penalty_and_limit():
    result = select_recommendations(
        chain_candidates(9), random.Random(42), chain_limit=0, chain_exempt_ids={"0", "1"},
    )
    assert [item.restaurant.id for item in result[:2]] == ["0", "1"]
    assert "2" not in {item.restaurant.id for item in result}


def test_five_decks_use_fifty_unique_restaurants_with_enough_candidates():
    from collections import Counter

    candidates = candidates_with_scores(list(range(54)))
    last_seen = {}
    exposures = Counter()
    for seed in range(5):
        result = select_recommendations(
            candidates, random.Random(seed), session_exposure_counts=exposures,
            session_last_exposure_rounds=last_seen,
        )
        ids = [item.restaurant.id for item in result]
        assert len(ids) == 10 and set(ids).isdisjoint(exposures)
        last_seen.update(dict.fromkeys(ids, seed + 1))
        exposures.update(ids)
    assert len(exposures) == 50


def test_recent_exposures_are_relaxed_oldest_first_even_for_exploration():
    candidates = candidates_with_scores(list(range(12)))
    last_seen = {"1": 4, "2": 2, "3": 2, "4": 3, "5": 3, "6": 4}
    exposures = {"0": 1, "1": 2, "2": 1, "3": 1, "4": 1, "5": 1, "6": 1}
    result = select_recommendations(
        candidates, random.Random(42), session_exposure_counts=exposures,
        session_last_exposure_rounds=last_seen,
    )
    assert {item.restaurant.id for item in result} == set(map(str, range(12))) - {"1", "6"}
    assert [item.is_exploration for item in result] == [False] * 6 + [True] * 4
