"""First-login cuisine options, skip rules, legacy preferences, and their effect on scoring.

The options are checked against the published 753-restaurant catalog. Every API test here
uses the in-memory repository with development identities, never Supabase.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import Settings
from dependencies import utc_now
from main import create_app
from schemas import FilteredRestaurant, UserHistory, UserPreferences
from services.scoring import MATCHES_PREFERRED_CUISINE, PREFERRED_CUISINE_MATCH_SCORE, score_restaurants
import os
import shutil

from repositories.restaurant_repository import RealRestaurantRepository

# Defined here because the navigation-link tests, which held these paths, depend on private
# research data and are not part of the public portfolio.
ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
CATALOG = ROOT / "data/routing/production-restaurant-enrichment/ai-merged/restaurants_real.json"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
ENGINE = shutil.which("node") or (JSC if os.path.exists(JSC) else None)

pytestmark = pytest.mark.skipif(ENGINE is None, reason="needs Node.js or macOS JavaScriptCore")

MAX_PREFERRED_CUISINES = 30  # api_schemas.PreferenceInput.preferred_cuisines max_length
LEGACY_CODES = ["rice_bowls", "noodles", "taiwanese", "korean", "breakfast", "brunch"]
# Restaurants in the published catalog with at least one of the option's codes.
EXPECTED_COVERAGE = {
    "麵食": 55, "日式・丼飯": 45, "中式・港式・川味": 43, "美式・炸雞・牛排": 37,
    "早餐・早午餐": 36, "東南亞": 30, "台式小吃・滷味": 28, "便當・自助餐": 26, "義式": 21,
    "水餃・鍋貼": 18, "咖哩・印度": 14, "火鍋": 11, "韓式": 9, "咖啡・甜點・飲料": 180,
}
NTU = {"latitude": 25.0174, "longitude": 121.5405}
NOON = datetime(2026, 12, 9, 4, tzinfo=timezone.utc)  # Wednesday 12:00 in Taipei


def run_js(tmp_path, expression):
    from subprocess import run
    runner = tmp_path / "options.js"
    runner.write_text((FRONTEND / "cuisine-options.js").read_text(encoding="utf-8")
                      + "\nconst emit = typeof console !== 'undefined' ? console.log : print;\n"
                      + f"emit(JSON.stringify({expression}));\n", encoding="utf-8")
    return json.loads(run([ENGINE, str(runner)], capture_output=True, text=True, timeout=60, check=True).stdout)


def toggle(tmp_path, saved, *labels):
    """Start from saved codes, click each labelled option in order, return the saved list."""
    clicks = "".join(
        f"p = toggleCuisineOption(p, CUISINE_OPTIONS.find((o) => o.label === {json.dumps(label)}));"
        for label in labels)
    return run_js(tmp_path, f"(() => {{ let p = new Set({json.dumps(saved)}); {clicks} return {{ codes: [...p], "
                            "selected: CUISINE_OPTIONS.filter((o) => cuisineOptionSelected(o, p)).map((o) => o.label) }; })()")


def onboarding(tmp_path, me):
    return run_js(tmp_path, f"needsCuisineOnboarding({json.dumps(me)})")


@pytest.fixture(scope="module")
def options(tmp_path_factory):
    return run_js(tmp_path_factory.mktemp("options"), "CUISINE_OPTIONS")


@pytest.fixture(scope="module")
def catalog():
    if not CATALOG.exists():
        pytest.skip("published restaurant catalog is absent")
    return RealRestaurantRepository(CATALOG).list_restaurants()


def test_every_option_uses_existing_catalog_codes_and_the_coverage_is_known(options, catalog):
    assert len(catalog) == 753
    tags = {code for restaurant in catalog for code in restaurant.cuisines}
    assert [option["label"] for option in options] == list(EXPECTED_COVERAGE)
    assert options[-1]["label"] == "咖啡・甜點・飲料"
    for option in options:
        assert option["codes"] and set(option["codes"]) <= tags, option
        matched = [r for r in catalog if set(r.cuisines) & set(option["codes"])]
        assert len(matched) == EXPECTED_COVERAGE[option["label"]], option["label"]
    covered = {r.id for r in catalog if set(r.cuisines) & {c for o in options for c in o["codes"]}}
    tagged = {r.id for r in catalog if r.cuisines}
    assert (len(tagged), len(covered)) == (500, 490)


def test_selecting_everything_stays_within_the_backend_limit(tmp_path, options):
    codes = [code for option in options for code in option["codes"]]
    assert len(codes) == len(set(codes)) == MAX_PREFERRED_CUISINES
    everything = toggle(tmp_path, [], *[option["label"] for option in options])
    assert sorted(everything["codes"]) == sorted(codes)
    assert len(everything["selected"]) == len(options) == 14


def test_page_has_no_placeholder_or_developer_text():
    page = (FRONTEND / "index.html").read_text(encoding="utf-8")
    script = (FRONTEND / "app.js").read_text(encoding="utf-8")
    section = page[page.index('id="onboardingView"'):page.index("</section>", page.index('id="onboardingView"'))]
    renderer = script[script.index("function renderQuiz()"):script.index("function clearRound()")]
    for text in ("待確認", "尚未定義", "南洋料理", "川味酸辣", "健康餐盒", "重口味", "蔬食輕食"):
        assert text not in section and text not in renderer
    assert "const quiz" not in script and "button.disabled" not in renderer
    assert 'id="skipPrefBtn"' in page and "略過，直接開始" in page
    assert page.index('src="cuisine-options.js"') < page.index('src="app.js"')


def test_legacy_preferences_are_shown_and_kept_without_being_expanded(tmp_path, options):
    for code in LEGACY_CODES:
        assert any(code in option["codes"] for option in options), code
    saved = ["rice_bowls", "breakfast", "mystery_code"]
    untouched = toggle(tmp_path, saved)
    assert untouched == {"codes": saved, "selected": ["日式・丼飯", "早餐・早午餐"]}
    # Adding another option leaves the older codes exactly as they were.
    added = toggle(tmp_path, saved, "麵食")
    assert added["codes"] == saved + ["noodles"]
    # Removing a partly saved option removes only its codes; unknown codes stay.
    removed = toggle(tmp_path, saved, "日式・丼飯")
    assert removed == {"codes": ["breakfast", "mystery_code"], "selected": ["早餐・早午餐"]}
    again = toggle(tmp_path, saved, "日式・丼飯", "日式・丼飯")
    assert again["codes"] == ["breakfast", "mystery_code", "japanese", "rice_bowls"]
    assert toggle(tmp_path, [], "韓式", "韓式") == {"codes": [], "selected": []}


@pytest.mark.parametrize("budget,cuisines,swipes,expected", [
    (None, [], 0, True),          # brand-new account
    (None, [], 1, False),         # skipped, then swiped
    (200, [], 0, False),          # saved with no cuisine chosen
    (None, ["noodles"], 0, False),
    (150, ["rice_bowls"], 4, False),  # existing account
])
def test_first_login_setup_appears_only_for_untouched_accounts(tmp_path, budget, cuisines, swipes, expected):
    me = {"preferences": {"preferred_budget": budget, "preferred_cuisines": cuisines}, "swipe_count": swipes}
    assert onboarding(tmp_path, me) is expected


@pytest.fixture
def client(catalog):
    app = create_app(Settings(environment="development", enable_dev_auth=True,
                              restaurant_data_source="real", real_catalog_path=CATALOG))
    app.dependency_overrides[utc_now] = lambda: NOON
    return TestClient(app, headers={"X-Dev-User-Id": "user-new"})


def recommend(client):
    response = client.post("/api/recommendations", json=NTU | {
        "max_budget": 1000, "max_walking_minutes": 60, "meal_period": "lunch"})
    assert response.status_code == 200, response.text
    return response.json()


def test_new_account_flow_preferences_raise_matching_restaurants_by_twenty(tmp_path, client, options):
    me = client.get("/api/me").json()
    assert onboarding(tmp_path, me) is True
    before = recommend(client)
    assert all(card["score_breakdown"]["preference_score"] == 0 for card in before["restaurants"])

    chosen = toggle(tmp_path, me["preferences"]["preferred_cuisines"], "麵食", "日式・丼飯")["codes"]
    saved = client.post("/api/preferences", json={"preferred_cuisines": chosen, "preferred_budget": 200})
    assert saved.status_code == 200
    me = client.get("/api/me").json()
    assert sorted(me["preferences"]["preferred_cuisines"]) == ["japanese", "noodles", "rice_bowls"]
    assert onboarding(tmp_path, me) is False

    after = recommend(client)
    # Preferences reorder candidates; they never remove one.
    assert after["eligible_count"] == before["eligible_count"]
    assert any(MATCHES_PREFERRED_CUISINE in card["reasons"] for card in after["restaurants"])
    for card in after["restaurants"]:
        matches = bool(set(card["restaurant"]["cuisines"]) & set(chosen))
        assert card["score_breakdown"]["preference_score"] == (20.0 if matches else 0.0)
        assert (MATCHES_PREFERRED_CUISINE in card["reasons"]) is matches


def test_skipping_then_swiping_stops_the_prompt_and_reset_can_save_later(tmp_path, client, catalog):
    me = client.get("/api/me").json()
    assert onboarding(tmp_path, me) is True
    # Skip saves nothing.
    assert client.get("/api/me").json()["preferences"] == me["preferences"]
    card = recommend(client)["restaurants"][0]
    response = client.post("/api/swipes", json={"event_id": "skip-1", "restaurant_id": card["restaurant"]["id"],
                                                "direction": "right"})
    assert response.status_code in (200, 201)
    assert onboarding(tmp_path, client.get("/api/me").json()) is False
    # 重設偏好 still saves normally, and cancelling a choice saves its removal.
    picked = toggle(tmp_path, [], "韓式", "火鍋", "韓式")["codes"]
    assert client.post("/api/preferences", json={"preferred_cuisines": picked, "preferred_budget": 180}).status_code == 200
    assert client.get("/api/me").json()["preferences"]["preferred_cuisines"] == ["hotpot"]


def test_legacy_codes_round_trip_through_the_api_unchanged(tmp_path, client):
    legacy = ["rice_bowls", "breakfast", "korean"]
    client.post("/api/preferences", json={"preferred_cuisines": legacy, "preferred_budget": 150})
    stored = client.get("/api/me").json()["preferences"]["preferred_cuisines"]
    assert sorted(stored) == sorted(legacy)
    resaved = toggle(tmp_path, stored, "麵食")["codes"]
    client.post("/api/preferences", json={"preferred_cuisines": resaved, "preferred_budget": 150})
    assert sorted(client.get("/api/me").json()["preferences"]["preferred_cuisines"]) == sorted(legacy + ["noodles"])


def test_every_option_bonus_is_flat_and_untagged_restaurants_still_take_part(options, catalog):
    everything = [code for option in options for code in option["codes"]]
    preferences = UserPreferences(user_id="u", preferred_cuisines=everything)
    candidates = [FilteredRestaurant(restaurant=r, distance_meters=100, walking_minutes=1.3) for r in catalog]
    scored = score_restaurants(candidates, catalog, preferences, UserHistory(user_id="u"), NOON)
    assert len(scored) == len(catalog)
    by_id = {item.restaurant.id: item for item in scored}
    multi = [r for r in catalog if len(set(r.cuisines) & set(everything)) >= 2]
    untagged = [r for r in catalog if not r.cuisines]
    assert multi and len(untagged) == 253
    for restaurant in multi:
        assert by_id[restaurant.id].score_breakdown.preference_score == PREFERRED_CUISINE_MATCH_SCORE == 20.0
    for restaurant in untagged:
        assert by_id[restaurant.id].score_breakdown.preference_score == 0
        assert MATCHES_PREFERRED_CUISINE not in by_id[restaurant.id].reasons
