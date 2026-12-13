"""Terminal demo for the existing recommendation engine."""

import argparse
import json
import os
from datetime import datetime
from math import isfinite
from random import Random

from pydantic import ValidationError

from repositories.collection_repository import JsonCollectionRepository
from repositories.restaurant_repository import PRODUCT_RULES_PATH, JsonRestaurantRepository
from repositories.user_repository import DEFAULT_DATA_PATH, JsonUserRepository
from schemas import (
    RecommendationRequest,
    RestaurantCollection,
    RecommendedRestaurant,
    Restaurant,
    UserHistory,
    UserPreferences,
)
from services.distance_provider import DistanceProviderUnavailable, get_distance_provider
from services.opening_hours import TAIPEI
from services.recommender import recommend_restaurants

METHODS = {"haversine": "Haversine 基礎模式", "walking_network": "Walking Network 路網模式"}
REASONS = {
    "matches_preferred_cuisine": "符合料理偏好",
    "positive_cuisine_swipe_history": "類似料理的滑卡紀錄帶來加分",
    "negative_cuisine_swipe_history": "類似料理的滑卡紀錄帶來扣分",
    "positive_past_rating": "過往餐後評價帶來加分",
    "negative_past_rating": "過往餐後評價帶來扣分",
    "recently_visited": "近期已用餐，暫時降低推薦分數",
    "random_exploration": "從其餘合格餐廳隨機抽出，提供新選擇",
}
MEALS = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐", "late_night": "宵夜"}
DIETS = {"vegetarian": "素食", "vegan": "純素", "no_beef": "不含牛肉", "no_pork": "不含豬肉"}
EXCLUSIONS = {
    "outside_collection": "不在指定集合",
    "meal_period_mismatch": "不符合餐別",
    "dietary_unknown": "無法確認飲食限制",
    "dietary_mismatch": "不符合飲食限制",
    "closed_now": "目前打烊",
    "over_budget": "超過預算",
    "beyond_cutoff": "超過步行上限",
    "unreachable": "路網不可達",
    "unreachable_or_beyond_cutoff": "路網不可達或超過搜尋範圍",
    "snap_too_far": "座標距可吸附路網太遠",
    "closed_at_arrival": "預計抵達時已打烊",
}
WARNINGS = {
    "open_status_unknown": "營業狀態未知",
    "meal_period_unknown": "餐別資料未知",
    "arrival_open_status_unknown": "無法確認抵達時是否營業",
    "opening_hours_conflict": "每週時段與即時標記衝突，採用每週時段",
    "budget_fit_unknown": "價格資料不足，無法確認是否符合預算",
}
REQUEST_FIELDS = (
    ("max_budget", "最大預算（元）", "請輸入大於 0 的整數。"),
    ("max_walking_minutes", "最大步行時間（分鐘）", "請輸入大於 0 的有限數值。"),
    ("latitude", "緯度", "請輸入 -90 至 90 之間的數值。"),
    ("longitude", "經度", "請輸入 -180 至 180 之間的數值。"),
)
User = tuple[UserPreferences, UserHistory]


def choose(prompt: str, options: list[str]) -> int:
    for index, option in enumerate(options, 1):
        print(f"{index}. {option}")
    choices = {str(index): index - 1 for index in range(1, len(options) + 1)}
    while True:
        value = input(prompt).strip()
        if value in choices:
            return choices[value]
        print("輸入錯誤，請輸入選單上的數字。")


def load_demo_users() -> list[User]:
    # The repository supports lookup by ID. Read the fixture only to discover IDs.
    repository = JsonUserRepository()
    with DEFAULT_DATA_PATH.open(encoding="utf-8") as source:
        user_ids = [record["user_id"] for record in json.load(source)]
    users = []
    for user_id in user_ids:
        account = repository.get_preferences_and_history(user_id)
        if account is not None:
            users.append(account)
    return users


def select_user(users: list[User], restaurant_names: dict[str, str]) -> User:
    labels = []
    for preferences, history in users:
        if history.swipes or history.ratings or history.meals:
            label = "有歷史紀錄的使用者"
        elif preferences.preferred_cuisines:
            label = "有明確料理偏好的使用者"
        else:
            label = "新使用者"
        labels.append(f"{label}（{preferences.user_id}）")

    print("\n選擇模擬使用者")
    preferences, history = users[choose("請選擇：", labels)]
    cuisines = "、".join(preferences.preferred_cuisines) or "未設定"
    budget = preferences.preferred_budget
    budget_text = f"{budget} 元" if budget is not None else "未設定"
    print(f"料理偏好：{cuisines}\n預算偏好：{budget_text}")

    swipes = [
        (record.restaurant_id, "右滑" if record.direction == "right" else "左滑",
         record.timestamp)
        for record in history.swipes
    ]
    ratings = [
        (record.restaurant_id, f"{record.rating}／5 分", record.timestamp)
        for record in history.ratings
    ]
    meals = [
        (record.restaurant_id, "已用餐", record.timestamp) for record in history.meals
    ]
    for label, records in (("滑卡紀錄", swipes), ("餐後評價", ratings), ("用餐紀錄", meals)):
        print(f"{label}：")
        if not records:
            print("  無")
        for restaurant_id, detail, timestamp in records:
            name = restaurant_names.get(restaurant_id, restaurant_id)
            print(f"  {name}｜{detail}｜{timestamp.isoformat(sep=' ', timespec='minutes')}")
    return preferences, history


def read_request(
    current: RecommendationRequest, *, include_location: bool
) -> RecommendationRequest:
    fields = REQUEST_FIELDS if include_location else REQUEST_FIELDS[:2]
    for field, label, error in fields:
        default = getattr(current, field)
        while True:
            value = input(f"{label} [{default:g}]：").strip()
            if not value:
                break
            try:
                updated = RecommendationRequest.model_validate(
                    {**current.model_dump(), field: value}
                )
                if isfinite(updated.max_walking_minutes):
                    current = updated
                    break
            except ValidationError:
                pass
            print(f"輸入錯誤，{error}")
    return current


def read_product_filters(
    request: RecommendationRequest, collections: list[RestaurantCollection],
) -> RecommendationRequest:
    meals = list(MEALS)
    meal_index = choose("用餐時段：", ["不限餐別", *MEALS.values()])
    diets = list(DIETS)
    print("飲食限制（多項條件須同時符合，標籤代表有符合條件的餐點）")
    for number, label in enumerate(DIETS.values(), 1):
        print(f"{number}. {label}")
    while True:
        entries = input("以空格分隔編號，Enter 表示不限：").split()
        if all(entry in {"1", "2", "3", "4"} for entry in entries):
            dietary = [diets[int(entry) - 1] for entry in dict.fromkeys(entries)]
            break
        print("輸入錯誤，請輸入 1 至 4 的編號。")
    collection_index = choose("餐廳範圍：", ["全部餐廳", *(item.name for item in collections)])
    return request.model_copy(update={
        "meal_period": meals[meal_index - 1] if meal_index else None,
        "dietary_requirements": dietary,
        "collection_id": collections[collection_index - 1].id if collection_index else None,
    })


def format_price(restaurant: Restaurant) -> str:
    minimum, maximum = restaurant.price_min, restaurant.price_max
    if minimum is not None and maximum is not None:
        return f"{minimum}–{maximum} 元"
    if minimum is not None:
        return f"{minimum} 元起（最高價未知）"
    if maximum is not None:
        return f"最高 {maximum} 元（最低價未知）"
    return "未知"


def show_restaurant(rank: int, item: RecommendedRestaurant) -> None:
    restaurant = item.restaurant
    kind = "隨機探索" if item.is_exploration else "高分推薦"
    cuisines = "、".join(restaurant.cuisines) or "未知"
    statuses = {True: "營業中", False: "未營業", None: "未知"}
    opening = statuses[item.open_now]
    arrival = item.arrival_at.strftime("%m/%d %H:%M %Z") if item.arrival_at is not None else "未知"
    meals = "未知" if restaurant.meal_periods is None else (
        "、".join(MEALS[meal] for meal in restaurant.meal_periods) or "無已列餐別"
    )
    diets = "未知" if restaurant.dietary_tags is None else (
        "、".join(DIETS[tag] for tag in restaurant.dietary_tags) or "無已確認選項"
    )
    scores = item.score_breakdown
    reasons = "、".join(REASONS.get(code, code) for code in item.reasons) or "無加扣分理由"
    warnings = "、".join(WARNINGS.get(code, code) for code in item.warnings) or "無"
    print(f"\n第 {rank} 名｜{restaurant.name}｜{kind}")
    print(f"  料理類型：{cuisines}｜價格：{format_price(restaurant)}｜營業狀態：{opening}")
    print(f"  餐別：{meals}｜飲食選項：{diets}")
    print(f"  預計抵達：{arrival}｜抵達時營業：{statuses[item.open_at_arrival]}")
    print(f"  {METHODS[item.distance_method]}｜估算距離：{item.distance_meters:.2f} 公尺｜"
          f"預估步行：{item.walking_minutes:.2f} 分鐘")
    print(f"  個人化總分：{item.score:.2f}")
    print(
        f"  P 料理偏好：{scores.preference_score:.2f}｜W 滑卡：{scores.swipe_score:.2f}｜"
        f"R 餐後評價：{scores.rating_score:.2f}｜M 最近用餐扣分：{scores.recent_meal_score:.2f}"
    )
    print(f"  推薦原因：{reasons}\n  資料警告：{warnings}")


def swipe_restaurants(recommendations: list[RecommendedRestaurant]) -> None:
    if not recommendations:
        return

    candidates: list[RecommendedRestaurant] = []
    total = len(recommendations)
    while not candidates:
        for rank, item in enumerate(recommendations, 1):
            remaining = total - rank
            print(f"\n卡片 {rank}/{total}｜已加入候選 {len(candidates)} 家｜後續剩餘 {remaining} 張")
            show_restaurant(rank, item)
            commands = {"R": "右滑加入候選", "L": "左滑跳過"}
            if candidates:
                commands["Q"] = "現在決定"
            prompt = "｜".join(f"{key} {label}" for key, label in commands.items()) + "："
            while True:
                action = input(prompt).strip().upper()
                if action in commands:
                    break
                print(f"輸入錯誤，請輸入 {'、'.join(commands)}。")
            if action == "Q":
                break
            if action == "L":
                print("已跳過。")
                continue

            candidates.append(item)
            print("已加入候選。")
            if len(candidates) == 3:
                break

        if not candidates:
            print("\n本輪沒有加入候選餐廳。")
            if choose("請選擇：", ["重新瀏覽", "結束本次推薦"]) == 1:
                return

    print("\n本輪候選清單")
    options = [item.restaurant.name for item in candidates]
    selected = choose("今天就吃哪家？", [*options, "本輪先不選"])
    if selected < len(candidates):
        print(f"今天就吃這家：{candidates[selected].restaurant.name}")


def run_demo(method: str | None = None, seed: int | None = None) -> None:
    print("今天吃啥？— NTU Foodie 推薦 Demo")
    methods = list(METHODS) if method == "compare" else [method or os.getenv("DISTANCE_METHOD", "haversine")]
    providers = [(name, get_distance_provider(name)) for name in methods]
    print("步行距離與時間僅供估算，未經合法通行或安全性驗證。")
    restaurants = JsonRestaurantRepository(product_details_path=PRODUCT_RULES_PATH).list_restaurants()
    collection_repository = JsonCollectionRepository()
    users = load_demo_users()
    if not users:
        print("找不到可用的模擬使用者。")
        return
    restaurant_names = {restaurant.id: restaurant.name for restaurant in restaurants}
    preferences, history = select_user(users, restaurant_names)
    request = read_request(
        RecommendationRequest(
            max_budget=200, max_walking_minutes=15, latitude=25.017, longitude=121.539
        ),
        include_location=True,
    )

    collections = collection_repository.list_for_user(preferences.user_id)
    request = read_product_filters(request, collections)
    while True:
        now = datetime.now(TAIPEI)
        collection = next((item for item in collections if item.id == request.collection_id), None)
        meal = MEALS.get(request.meal_period, "不限")
        diets = "、".join(DIETS[tag] for tag in request.dietary_requirements) or "不限"
        scope = collection.name if collection else "全部餐廳"
        round_seed = seed
        if round_seed is None and len(providers) > 1:
            round_seed = Random().getrandbits(64)
        print(
            f"\n推薦條件：預算 {request.max_budget} 元｜"
            f"步行上限 {request.max_walking_minutes:g} 分鐘｜"
            f"座標 ({request.latitude:g}, {request.longitude:g})\n"
            f"餐別 {meal}｜飲食限制 {diets}｜範圍 {scope}"
        )
        if round_seed is not None:
            print(f"探索 seed：{round_seed}")
        for name, provider in providers:
            print(f"\n距離方法：{METHODS[name]}")
            result = recommend_restaurants(
                restaurants, request, preferences, history, now,
                Random(round_seed) if round_seed is not None else None,
                distance_provider=provider, collection=collection,
            )
            recommendations = result.restaurants
            print(f"\n原始餐廳：{len(restaurants)} 家｜通過硬性篩選：{result.eligible_count} 家｜"
                  f"最終推薦：{len(recommendations)} 家")
            if recommendations:
                print("\n完整推薦清單")
                for rank, item in enumerate(recommendations, 1):
                    show_restaurant(rank, item)
                if len(providers) == 1 and choose("\n請選擇：", ["開始逐張滑卡", "略過滑卡"]) == 0:
                    swipe_restaurants(recommendations)
            else:
                print("目前沒有符合條件的餐廳。")
                if collection is not None and not collection.restaurant_ids:
                    print("所選餐廳集合是空的。")
                if result.diagnostics is not None:
                    for code, count in result.diagnostics.exclusions.items():
                        if code in EXCLUSIONS:
                            print(f"  {EXCLUSIONS[code]}：{count} 家")
                print("可自行調整餐別、集合、預算或步行時間後再試。")

        print("\n下一步")
        action = choose("請選擇：", [
            "使用相同條件重新推薦", "修改預算、步行時間與篩選條件", "切換模擬使用者", "離開程式"
        ])
        if action == 1:
            request = read_product_filters(read_request(request, include_location=False), collections)
        elif action == 2:
            preferences, history = select_user(users, restaurant_names)
            collections = collection_repository.list_for_user(preferences.user_id)
            request = read_product_filters(request, collections)
        elif action == 3:
            return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distance-method", choices=[*METHODS, "compare"])
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    try:
        run_demo(args.distance_method, args.seed)
    except (DistanceProviderUnavailable, ValueError) as exc:
        parser.exit(1, f"推薦錯誤：{exc}\n")
    except (EOFError, KeyboardInterrupt):
        print()
    print("已離開推薦 Demo。")


if __name__ == "__main__":
    main()
