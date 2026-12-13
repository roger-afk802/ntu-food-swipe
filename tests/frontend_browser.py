"""Optional real-browser acceptance. Run with Playwright Chromium installed."""

import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


FRONTEND_PORT = str(free_port())
API_PORT = str(free_port())
BASE = f"http://127.0.0.1:{FRONTEND_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
DEV_URL = f"{BASE}/?dev=1&apiPort={API_PORT}"
GRAPH = "data/routing/direction-validation/default-walk.compact.json"
BACKEND = """
from os import environ
from datetime import datetime, timezone
import uvicorn
from dependencies import utc_now
from main import app
app.dependency_overrides[utc_now] = lambda: datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
uvicorn.run(app, host='127.0.0.1', port=int(environ['PHASE81_API_PORT']), log_level='warning')
"""


@contextmanager
def server(args, url, env=None):
    with subprocess.Popen([sys.executable, *args], env=env) as process:
        try:
            for _ in range(80):
                if process.poll() is not None:
                    raise RuntimeError(f"Server exited: {url}")
                try:
                    with urlopen(url, timeout=1):
                        break
                except URLError:
                    time.sleep(0.05)
            else:
                raise RuntimeError(f"Server failed to start: {url}")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def login(page, user):
    page.select_option("#devUserSelect", user)
    page.click("#devLoginBtn")


def logout(page):
    # On phones the account actions sit behind the header's account menu.
    if page.locator("#accountToggle").is_visible():
        page.click("#accountToggle")
    page.click("#logoutBtn")


def api(page, path, data=None):
    return page.evaluate(
        """async ([path, data]) => {
          const response = await apiFetch(path, data ? { method: 'POST', body: data } : {});
          return response;
        }""",
        [path, data],
    )


def recommend(page, expect_cards=True):
    with page.expect_response(lambda response: response.url.endswith("/api/recommendations")) as wait:
        page.click("#startSwipeBtn")
    assert wait.value.ok
    if expect_cards:
        expect(page.locator("#swipeView")).to_be_visible()
    else:
        expect(page.locator("#status")).to_contain_text("沒有符合條件")
    return wait.value.json()


def swipe(page, selector):
    with page.expect_response(lambda response: response.url.endswith("/api/swipes")) as wait:
        page.click(selector)
    assert wait.value.ok
    return wait.value.json()


def verify_mode(browser, mode):
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        geolocation={"latitude": 25.017, "longitude": 121.539},
        permissions=["geolocation"],
    )
    page = context.new_page()
    errors = []
    external = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: external.append(request.url)
            if not request.url.startswith((API, BASE)) else None)
    page.goto(BASE)
    expect(page.locator("#devLogin")).to_be_hidden()
    page.goto(DEV_URL)
    login(page, "user-new")
    expect(page.locator("#onboardingView")).to_be_visible()
    page.locator("#quizContainer").get_by_role("button", name="台式小吃・滷味", exact=True).click()
    page.locator("#defaultBudgetInput").fill("200")
    page.click("#savePrefBtn")
    expect(page.locator("#filterView")).to_be_visible()
    assert api(page, "/api/me")["preferences"]["preferred_cuisines"] == ["taiwanese", "braised_food"]
    page.click("#testLocationBtn")
    expect(page.locator("#locationStatus")).to_contain_text("模擬位置")
    page.click("#gpsBtn")
    expect(page.locator("#locationStatus")).to_contain_text("已取得 GPS 位置")
    expect(page.locator("#latInput")).to_have_value("25.017")
    page.fill("#walkInput", "20")
    page.check('#periodSelect input[value="dinner"]')
    page.select_option("#collectionSelect", "new-shortlist")
    before = recommend(page)
    assert len(before["restaurants"]) == 3
    assert all(card["distance_method"] == mode for card in before["restaurants"])

    # Abort the response after the server records it, then retry via the UI.
    posted = []

    def interrupt_swipe(route):
        posted.append(route.request.post_data_json)
        if len(posted) == 1:
            assert route.fetch().ok
            route.abort()
        else:
            route.continue_()

    page.route("**/api/swipes", interrupt_swipe)
    page.click("#swipeRightBtn")
    expect(page.locator("#status")).to_contain_text("無法連線後端")
    expect(page.locator("#candidateCount")).to_have_text("0")
    first = swipe(page, "#swipeRightBtn")
    assert posted[0] == posted[1]
    swipe(page, "#swipeRightBtn")
    swipe(page, "#swipeRightBtn")
    expect(page.locator("#candidateCount")).to_have_text("3")
    expect(page.locator("#swipeRightBtn")).to_be_disabled()
    expect(page.locator(".pick-eat-btn")).to_have_count(3)
    with page.expect_response(lambda response: response.url.endswith("/api/visits/select")) as selected:
        page.locator(".pick-eat-btn").first.click()
    assert selected.value.json()["restaurant_id"] == first["restaurant_id"]
    expect(page.locator("#reviewView")).to_be_visible()
    expect(page.locator("#mapsLink")).to_have_attribute("href", re.compile("travelmode=walking"))
    page.check('#starsSelect input[value="5"]')
    page.fill("#commentInput", "前端驗收")
    page.click("#submitReviewBtn")
    expect(page.locator("#filterView")).to_be_visible()
    after = recommend(page)
    before_card = next(card for card in before["restaurants"] if card["restaurant"]["id"] == first["restaurant_id"])
    after_card = next(card for card in after["restaurants"] if card["restaurant"]["id"] == first["restaurant_id"])
    assert after_card["score"] > before_card["score"]
    assert after_card["score_breakdown"]["recent_meal_score"] == 0
    assert api(page, "/api/me")["swipe_count"] == 3

    expect(page.locator("#swipeLeftBtn")).to_be_enabled()
    card_bounds = page.locator("#deckWrap .swipe-card").last.bounding_box()
    x = card_bounds["x"] + card_bounds["width"] / 2
    y = card_bounds["y"] + 50
    with page.expect_response(lambda response: response.url.endswith("/api/swipes")) as dragged:
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 110, y, steps=5)
        page.mouse.up()
    assert dragged.value.json()["direction"] == "left"
    for _ in after["restaurants"][1:]:
        swipe(page, "#swipeLeftBtn")
    expect(page.locator("#deckWrap")).to_contain_text("本輪沒有右滑")
    page.click("#backToFilterBtn")
    page.select_option("#collectionSelect", "new-empty")
    recommend(page, expect_cards=False)
    page.select_option("#collectionSelect", "new-shortlist")
    recommend(page)
    swipe(page, "#swipeRightBtn")
    page.click("#finishSwipeEarlyBtn")
    expect(page.locator(".pick-eat-btn")).to_have_count(1)
    assert api(page, "/api/me")["visit_count"] == 1
    logout(page)
    login(page, "user-active")
    expect(page.locator("#filterView")).to_be_visible()
    assert "new-shortlist" not in page.locator("#collectionSelect option").evaluate_all(
        "(options) => options.map(option => option.value)"
    )
    assert not errors, errors
    assert not external, external
    print(f"{mode}: {first['restaurant_id']} score {before_card['score']} → {after_card['score']}")
    context.close()


def main():
    assert Path(GRAPH).is_file(), "Prepare the approved C asset before running this acceptance test."
    with sync_playwright() as playwright, server(
        ["-m", "http.server", FRONTEND_PORT, "--bind", "127.0.0.1", "--directory", "frontend"], BASE,
    ):
        browser = playwright.chromium.launch()
        for mode in ("haversine", "walking_network"):
            env = dict(os.environ, APP_ENV="development", ENABLE_DEV_AUTH="1", CORS_ORIGINS=BASE,
                       DISTANCE_METHOD=mode, WALKING_NETWORK_PATH=GRAPH, PHASE81_API_PORT=API_PORT)
            with server(["-c", BACKEND], API + "/health", env):
                verify_mode(browser, mode)
        page = browser.new_page()
        page.goto(DEV_URL)
        login(page, "user-new")
        expect(page.locator("#status")).to_contain_text("無法連線後端")
        browser.close()
    print("Backend offline: actionable message displayed.")


if __name__ == "__main__":
    main()
