import pytest

from demo import swipe_restaurants
from schemas import RecommendedRestaurant, Restaurant, ScoreBreakdown


@pytest.fixture
def swipe(monkeypatch, capsys):
    def run(count, *actions):
        recommendations = [
            RecommendedRestaurant(
                restaurant=Restaurant(
                    id=f"test-{index}", name=f"測試餐廳 {index}", cuisines=["noodles"],
                    latitude=25.017, longitude=121.539,
                ),
                distance_meters=150,
                walking_minutes=2,
                score=0,
                score_breakdown=ScoreBreakdown(
                    preference_score=0, swipe_score=0, rating_score=0,
                    recent_meal_score=0, total_score=0,
                ),
                reasons=[],
                is_exploration=False,
            )
            for index in range(1, count + 1)
        ]
        inputs = iter(actions)
        prompts = []

        def respond(prompt):
            prompts.append(prompt)
            return next(inputs)

        monkeypatch.setattr("builtins.input", respond)
        swipe_restaurants(recommendations)
        assert next(inputs, None) is None
        return capsys.readouterr().out, prompts

    return run


def test_third_right_swipe_goes_straight_to_selection(swipe):
    output, prompts = swipe(6, "R", "L", "R", "R", "3")
    assert prompts[-1] == "今天就吃哪家？"
    assert "繼續滑卡" not in output
    assert "卡片 4/6｜已加入候選 2 家｜後續剩餘 2 張" in output
    assert "卡片 5/6" not in output
    options = output.split("本輪候選清單", 1)[1]
    assert options.strip().splitlines() == [
        "1. 測試餐廳 1", "2. 測試餐廳 3", "3. 測試餐廳 4",
        "4. 本輪先不選", "今天就吃這家：測試餐廳 4",
    ]


@pytest.mark.parametrize("count", [1, 2])
def test_can_decide_early_with_fewer_than_three_candidates(swipe, count):
    output, prompts = swipe(5, *["R"] * count, "Q", str(count))
    assert "Q 現在決定" not in prompts[0]
    assert "Q 現在決定" in prompts[count]
    assert f"卡片 {count + 2}/5" not in output
    assert f"今天就吃這家：測試餐廳 {count}" in output


@pytest.mark.parametrize("count", [1, 2, 3])
def test_final_card_goes_straight_to_selection(swipe, count):
    output, _ = swipe(count, *["R"] * count, str(count))
    assert "繼續滑卡" not in output
    assert f"今天就吃這家：測試餐廳 {count}" in output


def test_all_left_can_end_without_selecting(swipe):
    output, prompts = swipe(3, "L", "L", "L", "2")
    assert "重新瀏覽" in output
    assert "結束本次推薦" in output
    assert "今天就吃哪家？" not in prompts


def test_all_left_can_restart_at_first_card(swipe):
    output, _ = swipe(2, "L", "L", "1", "R", "Q", "1")
    assert output.count("卡片 1/2｜已加入候選 0 家") == 2
    assert output.count("已加入候選。") == 1
    assert "今天就吃這家：測試餐廳 1" in output


def test_invalid_commands_retry_without_advancing_or_adding_candidates(swipe):
    output, prompts = swipe(2, "Q", "?", " r ", "invalid", "L", "99", "1")
    assert prompts[0] == prompts[1] == prompts[2]
    assert prompts[3] == prompts[4]
    assert output.count("卡片 1/2") == output.count("卡片 2/2") == 1
    assert output.count("已加入候選。") == 1
    assert output.count("輸入錯誤") == 4
    assert "今天就吃這家：測試餐廳 1" in output
