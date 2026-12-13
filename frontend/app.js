const $ = (id) => document.getElementById(id);
const query = new URLSearchParams(location.search);
const devMode = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname) && query.get("dev") === "1";
const requestedPort = Number(query.get("apiPort"));
const apiPort = devMode && Number.isInteger(requestedPort) && requestedPort >= 1024
  && requestedPort <= 65535 ? requestedPort : 8000;
// Production serves the page and API from one origin; local dev mode keeps the separate API port.
const config = Object.freeze({ apiBase: devMode ? `http://127.0.0.1:${apiPort}` : "", devMode });
// ?diag=1 shows location diagnostics in this page only. Nothing is stored or sent elsewhere.
const diagnosticsEnabled = query.get("diag") === "1";

const views = ["login", "onboarding", "filter", "swipe", "review"];
const mealLabels = { breakfast: "早餐", lunch: "午餐", dinner: "晚餐", late_night: "宵夜" };
const cuisineLabels = {
  american: "美式", barbecue: "燒烤", bento: "便當", braised_food: "滷味", breakfast: "早餐",
  brunch: "早午餐", buffet: "自助餐", cantonese: "粵式", chinese: "中式", coffee: "咖啡",
  dessert: "甜點", drinks: "飲料", dumplings: "水餃／鍋貼", health_food: "健康餐盒",
  hotpot: "火鍋", italian: "義式", japanese: "日式", korean: "韓式", malaysian: "馬來西亞料理",
  noodles: "麵食", rice_bowls: "丼飯", sichuan: "川味", taiwanese: "台式", thai: "泰式",
  vietnamese: "越式",
};
const dietLabels = { vegetarian: "素食", vegan: "純素", no_beef: "不吃牛肉", no_pork: "不吃豬肉" };
const dayLabels = { monday: "一", tuesday: "二", wednesday: "三", thursday: "四", friday: "五", saturday: "六", sunday: "日" };
const warningLabels = {
  open_status_unknown: "營業狀態未知", arrival_open_status_unknown: "抵達時營業狀態未知",
  opening_hours_conflict: "採用每週營業時段", budget_fit_unknown: "預算是否符合未知",
  budget_fit_possible: "可能符合預算，請確認實際餐價",
  meal_period_unknown: "餐別未知",
};
const reasonLabels = {
  matches_preferred_cuisine: "符合偏好料理", positive_cuisine_swipe_history: "曾右滑同類料理",
  negative_cuisine_swipe_history: "曾左滑同類料理", positive_past_rating: "曾給高評價",
  negative_past_rating: "曾給低評價", recently_visited: "近期去過",
};
const errorLabels = {
  401: devMode ? "無法確認開發身分，請確認後端已啟用開發測試模式。" : "登入已失效，請重新登入。",
  404: "餐廳、集合或選擇紀錄不存在，或目前帳號無法使用。",
  409: "這筆操作與已儲存的紀錄衝突，請返回後重新操作。",
  422: "輸入不符合 API 規格，請確認欄位後再試。",
  503: "服務暫時無法使用，請稍後再試。",
};
const openingLabels = (state) => state === null || state === undefined ? "未知" : state ? "營業" : "打烊";

// Swipe gesture: a card counts as swiped past this distance, or after a fast flick.
const SWIPE_THRESHOLD = 85;
const FLICK_SPEED = 0.6; // px per ms
const FLICK_MIN_DISTANCE = 32;
const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
const arrivalFormat = new Intl.DateTimeFormat("zh-TW", { timeStyle: "short", timeZone: "Asia/Taipei" });

let currentUser = null;
let accountEmail = null;
let preferred = new Set();
let busy = false;
let toastTimer;
let cards = [];
let index = 0;
let candidates = [];
let selecting = false;
let pendingSwipe = null;
let pendingVisit = null;
let pendingReview = null;
let visit = null;
let lastAdded = null;
// The location in the inputs and where it came from: gps, manual, or test (dev only).
let locationFix = null;
// The exact origin the current round of recommendations used; Google Maps starts there too.
let roundOrigin = null;
let lastRequestOrigin = null;
const exposureStorageKey = `ntu-foodie:exposures:${config.apiBase}`;
const maxExposureCount = 1_000_000;
let exposure = readExposure();
let exposureGeneration = 0;
let lastResultScope = null;

function readExposure() {
  try {
    return JSON.parse(sessionStorage.getItem(exposureStorageKey));
  } catch {
    return null;
  }
}

function saveExposure(value) {
  exposure = value;
  if (value === null) exposureGeneration += 1;
  try {
    if (value) sessionStorage.setItem(exposureStorageKey, JSON.stringify(value));
    else sessionStorage.removeItem(exposureStorageKey);
  } catch {
    // Keep using the in-memory counts if this browser blocks session storage.
  }
}

function exposureScope(filters) {
  return JSON.stringify([currentUser?.user_id, currentUser?.restaurant_data_source, filters]);
}

function filtersChanged() {
  const savedScope = lastResultScope ?? exposure?.scope;
  if (!savedScope || savedScope === exposureScope(recommendationFilters())) return;
  lastResultScope = null;
  saveExposure(null);
  $("filterResult").textContent = "";
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function icon(name) {
  const element = node("span", undefined, "icon");
  element.dataset.icon = name;
  element.setAttribute("aria-hidden", "true");
  return element;
}

// Errors stay on screen until dismissed or replaced; other messages fade out.
function notify(message, tone = "info") {
  $("status").textContent = message;
  $("toastText").textContent = message;
  $("toast").dataset.tone = tone;
  $("toast").classList.toggle("show", Boolean(message));
  clearTimeout(toastTimer);
  if (message && tone !== "error") toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2600);
}
$("toastClose").addEventListener("click", () => $("toast").classList.remove("show"));

function showView(name) {
  const view = $(name + "View");
  const changed = view.classList.contains("hidden");
  views.forEach((item) => $(item + "View").classList.toggle("hidden", item !== name));
  document.body.dataset.view = name;
  closeAccountMenu();
  if (!changed) return;
  // A new step starts at its top, with focus on its heading for keyboard and screen-reader users.
  window.scrollTo(0, 0);
  view.querySelector("h2[tabindex]")?.focus({ preventScroll: true });
}

async function apiFetch(path, { method = "GET", body, user = currentUser?.user_id } = {}) {
  const headers = {};
  if (config.devMode && user) headers["X-Dev-User-Id"] = user;
  if (!config.devMode) {
    const token = (await auth.session())?.access_token;
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(config.apiBase + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error(config.devMode
      ? "無法連線後端，請確認網路、API 服務及本機 CORS 設定，再重試。"
      : "無法連線伺服器，請確認網路後重試。");
  }
  if (!response.ok) {
    const error = new Error(errorLabels[response.status] ?? `API 錯誤（${response.status}）。`);
    error.status = response.status;
    if (response.status === 401 && !config.devMode) {
      await auth.signOut();
      setAccount(null);
      showView("login");
    }
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

// One operation at a time. Buttons pause while it runs so nothing is submitted twice
// (the pending event IDs make retries idempotent); the trigger shows a local spinner.
async function run(operation, trigger = null) {
  if (busy) return;
  busy = true;
  document.body.classList.add("is-busy");
  const controls = [...document.querySelectorAll("button")]
    .filter((item) => !item.disabled && item.id !== "toastClose");
  controls.forEach((item) => { item.disabled = true; });
  trigger?.classList.add("is-loading");
  trigger?.setAttribute("aria-busy", "true");
  $("status").textContent = "處理中…";
  try {
    await operation();
    if ($("status").textContent === "處理中…") $("status").textContent = "";
  } catch (error) {
    notify(error.message, "error");
  } finally {
    busy = false;
    document.body.classList.remove("is-busy");
    controls.forEach((item) => { item.disabled = false; });
    trigger?.classList.remove("is-loading");
    trigger?.removeAttribute("aria-busy");
    updateSwipeControls();
  }
}

function action(id, operation) {
  $(id).addEventListener("click", () => run(operation, $(id)));
}

function renderQuiz() {
  const grid = node("div", undefined, "cuisine-grid");
  grid.setAttribute("role", "group");
  grid.setAttribute("aria-label", "喜歡的料理（可複選）");
  for (const option of CUISINE_OPTIONS) {
    const chosen = cuisineOptionSelected(option, preferred);
    const button = node("button", undefined, "choice-btn cuisine-option");
    button.type = "button";
    button.append(node("span", chosen ? "✓" : "", "choice-mark"), node("span", option.label));
    button.classList.toggle("active", chosen);
    button.setAttribute("aria-pressed", String(chosen));
    button.addEventListener("click", () => {
      if (busy) return;
      preferred = toggleCuisineOption(preferred, option);
      renderQuiz();
    });
    grid.append(button);
  }
  const count = CUISINE_OPTIONS.filter((option) => cuisineOptionSelected(option, preferred)).length;
  $("quizCount").textContent = count ? `已選 ${count} 項` : "尚未選擇";
  $("quizContainer").replaceChildren(grid);
}

function showPreferences(firstTime) {
  preferred = new Set(currentUser.preferences.preferred_cuisines);
  $("onboardingTitle").textContent = firstTime ? "初次偏好設定" : "重設偏好";
  $("skipPrefBtn").textContent = firstTime ? "略過，直接開始" : "返回，不變更";
  renderQuiz();
  showView("onboarding");
}

function clearRound() {
  cards = [];
  index = 0;
  candidates = [];
  selecting = false;
  pendingSwipe = pendingVisit = pendingReview = visit = null;
  roundOrigin = null;
  lastAdded = null;
  $("deckWrap").replaceChildren();
  $("candidateList").replaceChildren();
  $("swipeView").classList.remove("is-deciding", "is-empty", "is-loading");
  $("reviewRestaurantTitle").textContent = "";
  $("mapsLink").removeAttribute("href");
  $("mapsHint").textContent = "";
  $("commentInput").value = "";
  $("saveToCollectionBtn").classList.remove("is-done");
}

// ---------- Account ----------

function closeAccountMenu() {
  $("accountPanel").classList.remove("open");
  $("accountToggle").setAttribute("aria-expanded", "false");
}

$("accountToggle").addEventListener("click", () => {
  const open = !$("accountPanel").classList.contains("open");
  $("accountPanel").classList.toggle("open", open);
  $("accountToggle").setAttribute("aria-expanded", String(open));
});
document.addEventListener("click", (event) => {
  if (!(event.target instanceof Element) || !event.target.closest(".account")) closeAccountMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && $("accountPanel").classList.contains("open")) {
    closeAccountMenu();
    $("accountToggle").focus();
  }
});

function setAccount(user) {
  if (!user || (exposure && (exposure.account !== user.user_id
      || exposure.source !== user.restaurant_data_source))) saveExposure(null);
  lastResultScope = null;
  $("filterResult").textContent = "";
  clearRound();
  currentUser = user;
  $("userInfo").textContent = !user ? "尚未登入"
    : config.devMode ? `開發測試模式 · ${user.user_id}` : (accountEmail ?? "已登入");
  $("logoutBtn").classList.toggle("hidden", !user);
  $("editPrefBtn").classList.toggle("hidden", !user);
  $("accountToggle").classList.toggle("hidden", !user);
  $("collectionSelect").replaceChildren(new Option("全部餐廳", ""));
  const real = user?.restaurant_data_source === "real";
  $("catalogAttribution").classList.toggle("hidden", !real);
  $("dietCoverage").classList.toggle("hidden", !real);
  $("dietarySelect").value = "";
  setDietary([]);
  preferred = new Set(user?.preferences.preferred_cuisines ?? []);
}

async function enterApp(user) {
  const me = await apiFetch("/api/me", { user });
  const collections = await apiFetch("/api/collections", { user });
  setAccount(me);
  renderCollections(collections);
  $("defaultBudgetInput").value = $("budgetInput").value = me.preferences.preferred_budget ?? 200;
  syncBudget();
  if (needsCuisineOnboarding(me)) showPreferences(true);
  else showView("filter");
}

action("devLoginBtn", async () => {
  if (!config.devMode) return;
  await enterApp($("devUserSelect").value);
});
action("googleLoginBtn", () => auth.signIn());
function renderCollections(collections, selected = "") {
  const select = $("collectionSelect");
  select.replaceChildren(new Option("全部餐廳", ""));
  collections.forEach((item) => select.add(new Option(item.name, item.id)));
  select.value = selected;
}

action("logoutBtn", async () => {
  if (!config.devMode) await auth.signOut();
  accountEmail = null;
  setAccount(null);
  showView("login");
});
action("editPrefBtn", () => showPreferences(false));
action("skipPrefBtn", () => {
  preferred = new Set(currentUser.preferences.preferred_cuisines);
  showView("filter");
});
action("savePrefBtn", async () => {
  const budget = readNumber("defaultBudgetInput", "預設預算");
  currentUser.preferences = await apiFetch("/api/preferences", {
    method: "POST", body: { preferred_cuisines: [...preferred], preferred_budget: budget },
  });
  $("budgetInput").value = budget;
  syncBudget();
  const diet = $("dietarySelect").value;
  setDietary(diet ? [diet] : []);
  filtersChanged();
  showView("filter");
  notify("料理偏好與預算已儲存。");
});

// ---------- Filters ----------

const dietaryInputs = () => [...$("dietaryFilter").querySelectorAll("input[type=checkbox]")];

function setDietary(values) {
  dietaryInputs().forEach((input) => { input.checked = values.includes(input.value); });
}

function periodValue() {
  return $("periodSelect").querySelector("input:checked")?.value ?? "";
}

function formatMinutes(value) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

// The slider covers the common 1–30 minutes; the number field accepts any value the API allows.
function syncWalk(source) {
  const range = $("walkRange");
  if (source === "range") $("walkInput").value = range.value;
  else if (Number.isFinite($("walkInput").valueAsNumber)) {
    range.value = String(Math.min(30, Math.max(1, Math.round($("walkInput").valueAsNumber))));
  }
  const minutes = $("walkInput").valueAsNumber;
  $("walkOutput").textContent = Number.isFinite(minutes) && minutes > 0 ? `${formatMinutes(minutes)} 分鐘` : "請輸入分鐘";
  range.style.setProperty("--fill", `${((Number(range.value) - 1) / 29) * 100}%`);
}

function syncBudget() {
  const budget = $("budgetInput").valueAsNumber;
  for (const chip of $("budgetQuick").querySelectorAll("[data-budget]")) {
    const active = Number(chip.dataset.budget) === budget;
    chip.classList.toggle("active", active);
    chip.setAttribute("aria-pressed", String(active));
  }
}

$("walkRange").addEventListener("input", () => {
  syncWalk("range");
  filtersChanged();
});
$("walkInput").addEventListener("input", () => syncWalk("input"));
$("budgetInput").addEventListener("input", syncBudget);
for (const chip of $("budgetQuick").querySelectorAll("[data-budget]")) {
  chip.addEventListener("click", () => {
    if (busy) return;
    $("budgetInput").value = chip.dataset.budget;
    syncBudget();
    filtersChanged();
  });
}

function setLocationState(state, message) {
  $("locationCard").dataset.state = state;
  $("locationStatus").textContent = message;
}

function setLocation(fix, label, state) {
  locationFix = fix;
  $("latInput").value = fix.latitude;
  $("lonInput").value = fix.longitude;
  setLocationState(state, label);
  filtersChanged();
  renderDiagnostics();
}

action("gpsBtn", async () => {
  // Location problems are shown in the location card itself; #status repeats them for screen readers.
  if (!navigator.geolocation) {
    setLocationState("error", "此瀏覽器不支援定位，請手動輸入座標。");
    $("manualCoords").open = true;
    $("status").textContent = $("locationStatus").textContent;
    return;
  }
  let position;
  try {
    position = await new Promise((resolve, reject) =>
      navigator.geolocation.getCurrentPosition(resolve, reject, GPS_OPTIONS));
  } catch (error) {
    setLocationState("error", geolocationFailureMessage(error));
    $("manualCoords").open = true;
    $("status").textContent = $("locationStatus").textContent;
    return;
  }
  const fix = gpsFix(position);
  const { accuracy } = fix;
  const time = new Date(fix.timestamp).toLocaleTimeString("zh-TW", { hour12: false });
  const precision = Number.isFinite(accuracy) ? `精度約 ${Math.round(accuracy)} 公尺` : "精度未知";
  const low = !(accuracy <= GPS_LOW_ACCURACY_METERS);
  const lowAccuracy = low ? "。精度偏低，建議到室外或稍後重新定位" : "";
  setLocation(fix, `已取得 GPS 位置（${precision}，${time}）${lowAccuracy}。`, low ? "warn" : "ok");
});
action("testLocationBtn", () => setLocation(
  { latitude: 25.017, longitude: 121.539, accuracy: null, timestamp: Date.now(), source: "test" },
  "台大模擬位置（測試座標）", "test"));
for (const field of ["latInput", "lonInput"]) {
  $(field).addEventListener("input", () => {
    locationFix = manualFix($("latInput").valueAsNumber, $("lonInput").valueAsNumber, Date.now());
    setLocationState("manual", "使用手動輸入的座標。");
    renderDiagnostics();
  });
}

function formatOrigin(origin) {
  if (!origin) return "（無）";
  const time = new Date(origin.timestamp).toLocaleTimeString("zh-TW", { hour12: false });
  const accuracy = Number.isFinite(origin.accuracy) ? `，精度 ${Math.round(origin.accuracy)} m` : "";
  return `${origin.latitude}, ${origin.longitude}（${origin.source}${accuracy}，${time}）`;
}

function renderDiagnostics(mapsOrigin) {
  if (!diagnosticsEnabled) return;
  const rows = [
    ["目前輸入／定位", formatOrigin(locationFix)],
    ["上次送出推薦的起點", formatOrigin(lastRequestOrigin)],
    ["本輪推薦起點", formatOrigin(roundOrigin)],
  ];
  if (mapsOrigin !== undefined) rows.push(["Google Maps origin", mapsOrigin ?? "（未指定，由 Google 自行定位）"]);
  $("diagPanel").replaceChildren(node("strong", "定位診斷（只顯示在此頁，不會儲存）"),
    ...rows.map(([label, value]) => node("div", `${label}：${value}`)));
}

function readNumber(id, label) {
  const input = $(id);
  if (!input.value || !input.checkValidity() || !Number.isFinite(input.valueAsNumber)) {
    throw new Error(`請輸入有效的${label}。`);
  }
  return input.valueAsNumber;
}

function toCard(item) {
  return { ...item.restaurant, estimate: item };
}

function recommendationFilters() {
  return {
    max_budget: $("budgetInput").valueAsNumber,
    max_walking_minutes: $("walkInput").valueAsNumber,
    latitude: $("latInput").valueAsNumber,
    longitude: $("lonInput").valueAsNumber,
    meal_period: periodValue() || null,
    dietary_requirements: dietaryInputs().filter((input) => input.checked).map((input) => input.value),
    collection_id: $("collectionSelect").value || null,
  };
}

// The conditions this round was requested with. They stay fixed for the round: changing them
// means going back to the filters, which clears the round, so the deck, the exposure counts and
// the navigation origin always belong to the same request.
function describeFilters(body) {
  const parts = [
    body.meal_period ? mealLabels[body.meal_period] : "不限餐別",
    `步行 ${formatMinutes(body.max_walking_minutes)} 分內`,
    `NT$${body.max_budget} 內`,
  ];
  if (body.dietary_requirements.length) parts.push(body.dietary_requirements.map((tag) => dietLabels[tag]).join("、"));
  if (body.collection_id) parts.push(`集合「${$("collectionSelect").selectedOptions[0]?.textContent ?? ""}」`);
  return parts.join(" · ");
}

const numericFilters = [
  ["budgetInput", "預算"], ["walkInput", "步行時間"], ["latInput", "緯度"], ["lonInput", "經度"],
];
for (const [id] of numericFilters) $(id).addEventListener("input", filtersChanged);
for (const id of ["periodSelect", "dietaryFilter", "collectionSelect"]) {
  $(id).addEventListener("change", filtersChanged);
}

function showDeckSkeleton() {
  const skeleton = node("div", undefined, "skeleton-card");
  skeleton.setAttribute("aria-hidden", "true");
  for (const name of ["eyebrow", "title", "stats", "line", "line", "line short"]) {
    skeleton.append(node("span", undefined, `sk sk-${name}`));
  }
  $("swipeView").classList.remove("is-deciding", "is-empty");
  $("swipeView").classList.add("is-loading");
  $("deckWrap").replaceChildren(skeleton);
  $("candidateList").replaceChildren();
  $("deckProgress").textContent = "載入中";
  $("roundSummary").textContent = "";
  $("eligibleCount").textContent = "";
  showView("swipe");
}

action("startSwipeBtn", async () => {
  for (const [id, label] of numericFilters) readNumber(id, label);
  const body = recommendationFilters();
  const { origin, error } = recommendationOrigin(locationFix, body.latitude, body.longitude, Date.now());
  if (error) {
    setLocationState("error", error);
    throw new Error(error);
  }
  lastRequestOrigin = origin;
  renderDiagnostics();
  const scope = exposureScope(body);
  if (exposure && exposure.scope !== scope) saveExposure(null);
  const generation = exposureGeneration;
  const counts = new Map(Object.entries(exposure?.counts ?? {}));
  const lastSeen = new Map(Object.entries(exposure?.lastSeen ?? {}));
  if (counts.size) body.session_exposure_counts = Object.fromEntries(counts);
  if (lastSeen.size) body.session_last_exposure_rounds = Object.fromEntries(lastSeen);

  // The deck skeleton appears only for a slow request, so fast answers do not flash.
  const skeleton = setTimeout(showDeckSkeleton, 250);
  let ready = false;
  try {
    const data = await apiFetch("/api/recommendations", { method: "POST", body });
    if (generation !== exposureGeneration || scope !== exposureScope(recommendationFilters())) return;
    const nextCards = data.restaurants.map(toCard);
    const nextIds = [...new Set(nextCards.map((card) => card.id))];
    const round = Math.min((exposure?.round ?? 0) + Number(nextIds.length > 0), maxExposureCount);
    for (const id of nextIds) {
      counts.set(id, Math.min((counts.get(id) ?? 0) + 1, maxExposureCount));
      lastSeen.set(id, round);
    }
    saveExposure({
      account: currentUser.user_id, source: currentUser.restaurant_data_source,
      scope, counts: Object.fromEntries(counts), round, lastSeen: Object.fromEntries(lastSeen),
    });
    lastResultScope = scope;
    clearRound();
    cards = nextCards;
    roundOrigin = origin;
    renderDiagnostics();
    const summary = `符合條件的餐廳：${data.eligible_count} 家`;
    $("filterResult").textContent = summary;
    const hasUnknownInfo = cards.some((card) => card.estimate.open_now == null
      || card.estimate.open_at_arrival == null || card.estimate.warnings.some(
        (warning) => warning === "budget_fit_unknown" || warning === "budget_fit_possible",
      ));
    $("eligibleCount").textContent = hasUnknownInfo
      ? `${summary}。部分餐廳的營業或預算資訊未確認，請查看卡片標示。` : summary;
    if (!cards.length) {
      const dietNote = currentUser?.restaurant_data_source === "real" && body.dietary_requirements.length
        ? "目前具明確飲食標示的店家有限。" : "";
      const walkingOnly = data.diagnostics?.remaining?.walking === 0 && data.diagnostics?.remaining?.budget > 0;
      const message = walkingOnly
        ? "步行範圍內沒有可到達的餐廳。起點可能不在台大周邊步行路網範圍內，請確認定位或座標，或放寬步行時間。"
        : `沒有符合條件的餐廳。${dietNote}可修改餐別、集合、預算或步行時間後再查詢。`;
      $("filterResult").textContent = `${summary}。${message}`;
      notify(message);
      return;
    }
    $("roundSummary").textContent = describeFilters(body);
    renderCandidates();
    renderDeck();
    showView("swipe");
    ready = true;
  } finally {
    clearTimeout(skeleton);
    $("swipeView").classList.remove("is-loading");
    if (!ready && !$("swipeView").classList.contains("hidden")) showView("filter");
  }
});

// ---------- Restaurant facts ----------

const priceBandLabels = {
  up_to_100: "NT$100 以下", "100_to_150": "NT$100–150", "150_to_200": "NT$150–200",
  "200_to_300": "NT$200–300", "300_to_500": "NT$300–500", "500_plus": "NT$500 以上",
};

function price(card) {
  if (card.price_band) return `估算 ${priceBandLabels[card.price_band]}`;
  const { price_min: low, price_max: high } = card;
  if (card.real_data?.price_status === "unknown") return "價格未確認";
  if (card.real_data?.price_status === "estimated") return `約 NT$${low}–${high}`;
  if (low !== null && high !== null) return `NT$${low}–${high}`;
  if (low !== null) return `NT$${low} 起`;
  if (high !== null) return `最高 NT$${high}`;
  return "價格未知";
}

const priceSources = {
  official_menu: "官方菜單",
  delivery_menu: "外送菜單參考，現場價格可能不同",
  brand_reference: "品牌價格參考，分店價格可能不同",
};

function formatTags(tags, labels) {
  return tags === null ? "未知" : tags.map((tag) => labels[tag] ?? tag).join("、") || "無";
}

function imageURL(value) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function cuisineText(card) {
  return card.cuisines.map((label) => cuisineLabels[label] ?? label).join(" · ") || "料理類型未知";
}

const openState = (state) => state === null || state === undefined ? "未確認" : state ? "營業中" : "打烊";
const budgetUnknown = (warning) => warning === "budget_fit_unknown" || warning === "budget_fit_possible";

// Walking, price and opening in three fixed cells, so every card reads the same way.
function cardStats(card) {
  const estimate = card.estimate;
  const stats = node("dl", undefined, "card-stats");
  const cell = (label, value, note, tone) => {
    const item = node("div", undefined, tone ? `stat ${tone}` : "stat");
    // Break only between words, so a range like NT$150–250 stays on one line.
    const amount = node("dd");
    value.split(" ").forEach((word, i) => amount.append(i ? " " : "", node("span", word, "nowrap")));
    item.append(node("dt", label), amount);
    if (note) item.append(node("p", note, "stat-note"));
    stats.append(item);
  };
  const route = estimate.distance_method === "walking_network" ? "路網估算" : "直線估算";
  cell("步行", `${estimate.walking_minutes.toFixed(1)} 分`, `${estimate.distance_meters.toFixed(0)} m · ${route}`);
  cell("價格", price(card), priceSources[card.real_data?.price_source] ?? null,
    card.real_data?.price_status === "unknown" ? "unknown" : null);
  const arrival = estimate.arrival_at ? `${arrivalFormat.format(new Date(estimate.arrival_at))} 抵達` : "抵達時間未知";
  cell("營業", openState(estimate.open_now), `${arrival} · ${openState(estimate.open_at_arrival)}`,
    estimate.open_now == null ? "unknown" : estimate.open_now ? "open" : "closed");
  return stats;
}

function cardReasons(estimate) {
  if (!estimate.reasons?.length) return null;
  const reason = node("p", undefined, "card-reason");
  reason.append(node("span", "推薦理由", "card-reason-label"),
    node("span", estimate.reasons.map((code) => reasonLabels[code] ?? code).join("、")));
  return reason;
}

// Every warning is listed; none is folded away.
function cardNotes(estimate) {
  const notes = node("ul", undefined, "card-notes");
  for (const code of estimate.warnings) {
    const item = node("li", undefined, "note warn");
    item.append(icon("alert"), node("span", warningLabels[code] ?? code));
    notes.append(item);
  }
  if (!estimate.warnings.some(budgetUnknown)) {
    const item = node("li", undefined, "note ok");
    item.append(icon("check"), node("span", "有價格資料支持符合預算"));
    notes.append(item);
  }
  return notes;
}

function cardFacts(card) {
  const estimate = card.estimate;
  const facts = node("dl", undefined, "card-facts");
  const fact = (label, value) => {
    const row = node("div");
    row.append(node("dt", label), node("dd", value));
    facts.append(row);
  };
  const hours = Object.entries(card.opening_hours ?? {}).map(([day, spans]) =>
    `週${dayLabels[day]} ${spans.map(({ start, end }) => `${start}–${end}`).join("、") || "公休"}`).join("；");
  const mealLabel = card.real_data?.meal_periods_status === "inferred" && card.meal_periods?.length
    ? "餐別（推估）" : "餐別";
  fact("地址", card.address ?? "未知");
  fact(mealLabel, formatTags(card.meal_periods, mealLabels));
  fact("飲食選項", formatTags(card.dietary_tags, dietLabels));
  fact("每週營業", hours || "未知");
  if (config.devMode) {
    const score = estimate.score_breakdown;
    fact("推薦分數", `${estimate.score}｜偏好 ${score.preference_score}／滑卡 ${score.swipe_score}／評價 ${score.rating_score}／近期 ${score.recent_meal_score}`);
  }
  return facts;
}

// ---------- Candidates and decision ----------

function renderCandidates() {
  $("candidateCount").textContent = candidates.length;
  [...$("candidateSlots").children].forEach((slot, i) => slot.classList.toggle("filled", i < candidates.length));
  const list = $("candidateList");
  list.replaceChildren();
  list.classList.toggle("decision-grid", selecting && candidates.length > 0);
  if (!candidates.length) list.append(node("p", "目前尚未加入候選餐廳。", "muted candidate-empty"));
  for (const card of candidates) list.append(selecting ? decisionCard(card) : candidateRow(card));
}

function candidateRow(card) {
  const row = node("div", undefined, card.id === lastAdded ? "candidate-item is-new" : "candidate-item");
  const text = node("div");
  text.append(node("strong", card.name),
    node("div", `步行 ${card.estimate.walking_minutes.toFixed(1)} 分 · ${price(card)}`, "muted"));
  row.append(text);
  return row;
}

function decisionCard(card) {
  const item = node("article", undefined, "candidate-item decision-card");
  item.append(node("p", cuisineText(card), "card-cuisine"), node("h3", card.name, "decision-name"));
  if (!card.real_data) item.append(node("span", "虛構測試資料", "badge warn"));
  item.append(cardStats(card));
  const reasons = cardReasons(card.estimate);
  if (reasons) item.append(reasons);
  item.append(cardNotes(card.estimate));
  const pageURL = businessPageURL(card);
  if (pageURL) {
    const page = node("a", "Google Maps 查看店家 ↗", "business-link");
    page.href = pageURL;
    page.target = "_blank";
    page.rel = "noopener noreferrer";
    item.append(page);
  }
  const button = node("button", "就吃這家", "primary large block pick-eat-btn");
  button.type = "button";
  button.addEventListener("click", () => run(() => chooseRestaurant(card), button));
  item.append(button);
  return item;
}

function updateSwipeControls() {
  $("swipeLeftBtn").disabled = $("swipeRightBtn").disabled = busy || selecting || index >= cards.length;
  $("finishSwipeEarlyBtn").disabled = busy || selecting || !candidates.length;
}

function googlePlacePanel(id) {
  const panel = node("div", undefined, "google-place");
  const button = node("button", "查詢 Google Maps 即時資料");
  button.type = "button";
  const result = node("div");
  result.setAttribute("aria-live", "polite");
  // Interacting with the result must not trigger a swipe gesture on the card.
  panel.addEventListener("pointerdown", (event) => event.stopPropagation());
  button.addEventListener("click", () => run(async () => {
    result.replaceChildren();
    result.classList.remove("google-place-result");
    let data;
    try {
      data = await apiFetch(`/api/restaurants/${encodeURIComponent(id)}/google-place`, { method: "POST" });
    } catch {
      data = { status: "unavailable" };
    }
    const messages = {
      quota_exhausted: "Google Maps 查詢額度已達上限，即時資訊未知。",
      needs_review: "Google Maps 分店資料待確認，即時資訊未知。",
      unlinked: "尚未確認 Google Maps 分店，即時資訊未知。",
      unavailable: "Google Maps 即時資料未知，請參考原卡片資訊。",
    };
    if (data.status !== "available") {
      result.textContent = messages[data.status] ?? messages.unavailable;
      return;
    }
    const details = data.details;
    const hours = details.currentOpeningHours;
    const business = {
      OPERATIONAL: "營運中", CLOSED_TEMPORARILY: "暫停營業", CLOSED_PERMANENTLY: "永久歇業",
      FUTURE_OPENING: "尚未開幕",
    }[details.businessStatus] ?? "未知";
    const money = (value) => value?.currencyCode === "TWD"
      ? Number(value.units) + value.nanos / 1e9 : null;
    const low = money(details.priceRange?.startPrice);
    const high = money(details.priceRange?.endPrice);
    const range = low !== null && high !== null && low <= high ? `NT$${low}–${high}`
      : low !== null && high === null ? `NT$${low} 起` : "未知";
    const logo = node("img", undefined, "google-maps-attribution");
    logo.src = "google-maps-attribution.png";
    logo.alt = "Google Maps";
    logo.setAttribute("translate", "no");
    result.classList.add("google-place-result");
    result.append(
      logo,
      node("p", `店家狀態：${business}｜目前：${openingLabels(hours?.openNow)}`),
      node("p", `營業時間：${hours?.weekdayDescriptions?.join("；") || "未知"}`),
      node("p", `參考價位：${range}｜評分：${details.rating == null ? "未知" : `${details.rating} / 5`}`),
    );
    for (const attribution of details.attributions) {
      const line = node("p");
      if (attribution.providerUri) {
        const link = node("a", attribution.provider);
        link.href = attribution.providerUri;
        line.append(link);
      } else line.textContent = attribution.provider;
      result.append(line);
    }
  }), button);
  panel.append(button, result);
  return panel;
}

// ---------- Deck ----------

const EMPTY_ROUND_ART = `<svg class="illus illus-empty" viewBox="0 0 160 120" aria-hidden="true" fill="none" stroke="#1a1814" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="80" cy="106" rx="54" ry="6" fill="#f2efe8" stroke="none"/><path d="M34 58h92a46 46 0 0 1-92 0z" fill="#fff"/><path d="M62 104h36"/><path d="M64 44c-4-6 4-10 0-17M80 40c-4-6 4-10 0-17M96 44c-4-6 4-10 0-17" stroke="#d4ccbf"/><path d="m104 50 22-26M112 52l20-20" stroke="#c0361b"/></svg>`;

function emptyRound() {
  const panel = node("div", undefined, "round-empty");
  panel.insertAdjacentHTML("afterbegin", EMPTY_ROUND_ART);
  panel.append(node("p", "本輪沒有右滑的餐廳", "round-empty-title"),
    node("p", "可返回條件篩選，再開始新一輪。", "muted"));
  return panel;
}

function renderDeck(advance = false) {
  const wrap = $("deckWrap");
  wrap.replaceChildren();
  wrap.style.setProperty("--pull", "0");
  const total = cards.length;
  $("deckProgress").textContent = `${Math.min(index + 1, total)} / ${total}`;
  $("deckMeterFill").style.width = total ? `${(Math.min(index, total) / total) * 100}%` : "0%";
  const deciding = selecting || index >= total;
  $("swipeView").classList.toggle("is-deciding", deciding && candidates.length > 0);
  $("swipeView").classList.toggle("is-empty", deciding && !candidates.length);
  if (deciding) {
    if (!candidates.length) wrap.append(emptyRound());
    return;
  }
  // Back cards first, so the top card is last in the document and paints on top.
  for (let i = Math.min(cards.length - 1, index + 2); i >= index; i--) {
    const card = cards[i];
    const estimate = card.estimate;
    const element = node("article", undefined, "swipe-card");
    element.dataset.depth = String(i - index);
    element.style.zIndex = String(100 - i);
    if (i !== index) element.setAttribute("aria-hidden", "true");
    if (advance && i - index === 2) element.classList.add("is-entering");
    for (const [text, className] of [["喜歡", "stamp stamp-like"], ["略過", "stamp stamp-pass"]]) {
      const stamp = node("span", text, className);
      stamp.setAttribute("aria-hidden", "true");
      element.append(stamp);
    }
    const details = node("div", undefined, "card-details");
    const photo = imageURL(card.image_url);
    if (photo) {
      const image = node("img", undefined, "card-photo");
      image.alt = card.name;
      image.src = photo;
      image.addEventListener("error", () => image.remove());
      details.append(image);
    }
    const top = node("div", undefined, "card-top");
    top.append(node("span", cuisineText(card), "card-cuisine"),
      node("span", estimate.is_exploration ? "探索推薦" : "推薦", estimate.is_exploration ? "card-kind explore" : "card-kind"));
    details.append(top, node("h3", card.name, "card-name"));
    if (!card.real_data) details.append(node("span", "虛構測試資料", "badge warn"));
    details.append(cardStats(card));
    const reasons = cardReasons(estimate);
    if (reasons) details.append(reasons);
    details.append(cardNotes(estimate), cardFacts(card));
    const businessURL = i === index ? businessPageURL(card) : null;
    if (businessURL) {
      const link = node("a", "Google Maps 查看店家 ↗", "business-link");
      link.href = businessURL;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      // Opening the business page must not start a swipe gesture on the card.
      link.addEventListener("pointerdown", (event) => event.stopPropagation());
      details.append(link);
    }
    if (i === index && card.navigation?.verified_google_place_id) {
      details.append(googlePlacePanel(card.id));
    }
    element.append(details);
    if (i === index) attachDrag(element);
    wrap.append(element);
  }
}

function finishSwipe() {
  selecting = true;
  renderCandidates();
  renderDeck();
  window.scrollTo(0, 0);
}

async function handleSwipe(direction, landed = null) {
  if (selecting || index >= cards.length) return;
  const card = cards[index];
  if (pendingSwipe && pendingSwipe.direction !== direction) {
    throw new Error("上一次滑卡尚未確認，請以原方向重試。");
  }
  pendingSwipe ??= { restaurant_id: card.id, direction, event_id: crypto.randomUUID() };
  await apiFetch("/api/swipes", { method: "POST", body: pendingSwipe });
  pendingSwipe = null;
  if (direction === "right") {
    candidates.push(card);
    lastAdded = card.id;
  }
  index += 1;
  // Let the card finish leaving before the deck moves up.
  await landed;
  if (candidates.length === 3 || index >= cards.length) finishSwipe();
  else {
    renderCandidates();
    renderDeck(true);
  }
}

const topCard = () => $("deckWrap").querySelector('.swipe-card[data-depth="0"]');

function dragTo(element, dx, dy) {
  const pull = Math.min(Math.abs(dx) / SWIPE_THRESHOLD, 1);
  element.style.transform = `translate3d(${dx}px, ${dy * 0.15}px, 0) rotate(${dx * 0.06}deg)`;
  element.style.setProperty("--like", String(dx > 0 ? pull : 0));
  element.style.setProperty("--pass", String(dx < 0 ? pull : 0));
  $("deckWrap").style.setProperty("--pull", String(pull));
}

function springBack(element) {
  element.classList.add("is-returning");
  element.style.transform = "";
  element.style.setProperty("--like", "0");
  element.style.setProperty("--pass", "0");
  $("deckWrap").style.setProperty("--pull", "0");
  setTimeout(() => element.classList.remove("is-returning"), 450);
}

function flyOut(element, direction) {
  if (!element) return Promise.resolve();
  const sign = direction === "right" ? 1 : -1;
  const distance = Math.max(window.innerWidth, 600) * 0.75 + element.offsetWidth;
  element.classList.remove("is-dragging", "is-returning");
  element.classList.add("is-leaving");
  // A leaving card is no longer the current one, for screen readers and page queries alike.
  element.setAttribute("aria-hidden", "true");
  element.style.setProperty(direction === "right" ? "--like" : "--pass", "1");
  element.style.transform = `translate3d(${sign * distance}px, 24px, 0) rotate(${sign * 22}deg)`;
  $("deckWrap").style.setProperty("--pull", "1");
  if (reducedMotion?.matches) return Promise.resolve();
  return new Promise((resolve) => setTimeout(resolve, 260));
}

// Buttons, keys and gestures all swipe through here; a failed request puts the card back.
function commitSwipe(direction) {
  if (busy || selecting || index >= cards.length) return;
  run(async () => {
    const landed = flyOut(topCard(), direction);
    try {
      await handleSwipe(direction, landed);
    } catch (error) {
      await landed;
      renderDeck();
      throw error;
    }
  });
}

function attachDrag(element) {
  let pointer = null;
  let startX = 0;
  let startY = 0;
  let dx = 0;
  let dy = 0;
  let dragging = false;
  let lastX = 0;
  let lastTime = 0;
  let speed = 0;
  element.addEventListener("pointerdown", (event) => {
    if (busy || pointer !== null || event.button !== 0) return;
    pointer = event.pointerId;
    startX = lastX = event.clientX;
    startY = event.clientY;
    lastTime = event.timeStamp;
    dx = dy = speed = 0;
    dragging = false;
  });
  element.addEventListener("pointermove", (event) => {
    if (event.pointerId !== pointer) return;
    dx = event.clientX - startX;
    dy = event.clientY - startY;
    if (!dragging) {
      if (Math.hypot(dx, dy) < 6) return;
      // A mostly vertical movement is page or card scrolling, never a swipe.
      if (Math.abs(dy) > Math.abs(dx)) {
        pointer = null;
        return;
      }
      dragging = true;
      element.setPointerCapture(pointer);
      element.classList.add("is-dragging");
    }
    const elapsed = event.timeStamp - lastTime;
    if (elapsed > 0) speed = (event.clientX - lastX) / elapsed;
    lastX = event.clientX;
    lastTime = event.timeStamp;
    dragTo(element, dx, dy);
  });
  const release = (event, cancelled) => {
    if (event.pointerId !== pointer) return;
    pointer = null;
    if (!dragging) return;
    dragging = false;
    element.classList.remove("is-dragging");
    const flick = Math.abs(speed) > FLICK_SPEED && Math.abs(dx) > FLICK_MIN_DISTANCE
      && Math.sign(speed) === Math.sign(dx);
    if (!cancelled && (Math.abs(dx) > SWIPE_THRESHOLD || flick)) commitSwipe(dx > 0 ? "right" : "left");
    else springBack(element);
  };
  element.addEventListener("pointerup", (event) => release(event, false));
  element.addEventListener("pointercancel", (event) => release(event, true));
}

$("swipeLeftBtn").addEventListener("click", () => commitSwipe("left"));
$("swipeRightBtn").addEventListener("click", () => commitSwipe("right"));

// ← and → swipe on the swipe view, but never while typing, using a form control,
// or with a menu or dialog open.
document.addEventListener("keydown", (event) => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if ($("swipeView").classList.contains("hidden") || selecting || busy || index >= cards.length) return;
  const target = event.target instanceof Element ? event.target : null;
  if (target?.closest("input, select, textarea, [contenteditable], dialog, [role=dialog], [role=menu]")) return;
  if (document.querySelector("dialog[open]") || $("accountPanel").classList.contains("open")) return;
  event.preventDefault();
  commitSwipe(event.key === "ArrowRight" ? "right" : "left");
});

action("backToFilterBtn", () => { clearRound(); showView("filter"); });
action("finishSwipeEarlyBtn", () => {
  if (pendingSwipe) throw new Error("請先重試已送出的滑卡。");
  if (candidates.length) finishSwipe();
});

// ---------- Review ----------

function getRating() {
  return Number($("starsSelect").querySelector("input:checked")?.value ?? 3);
}

function renderRating(preview = null) {
  const value = preview ?? getRating();
  $("starsSelect").querySelectorAll(".star").forEach((star, i) => star.classList.toggle("on", i < value));
  const shown = $("starsSelect").querySelector(`input[value="${value}"]`);
  $("starsLabel").textContent = shown?.getAttribute("aria-label") ?? "";
}

function setRating(value) {
  $("starsSelect").querySelectorAll("input").forEach((input) => { input.checked = Number(input.value) === value; });
  renderRating();
}

$("starsSelect").addEventListener("change", () => renderRating());
$("starsSelect").querySelectorAll(".star").forEach((star, i) => {
  star.addEventListener("pointerenter", (event) => { if (event.pointerType === "mouse") renderRating(i + 1); });
});
$("starsSelect").querySelector(".star-row").addEventListener("pointerleave", () => renderRating());

async function chooseRestaurant(card) {
  if (pendingVisit && pendingVisit.restaurant_id !== card.id) {
    throw new Error("上一次選擇尚未確認，請重試同一家餐廳。");
  }
  pendingVisit ??= { restaurant_id: card.id, event_id: crypto.randomUUID() };
  const selected = await apiFetch("/api/visits/select", { method: "POST", body: pendingVisit });
  if (selected.restaurant_id !== card.id || selected.event_id !== pendingVisit.event_id) {
    throw new Error("後端回傳的選擇紀錄不符，請重試同一家餐廳。");
  }
  visit = selected;
  pendingVisit = null;
  const directions = walkingDirections(card, roundOrigin);
  $("mapsLink").href = directions.url;
  $("mapsLink").textContent = !card.real_data
    ? "在 Google Maps 查看模擬座標的步行方向"
    : directions.method === "coordinates"
      ? "在 Google Maps 查看步行方向（終點為地圖座標）"
      : "在 Google Maps 查看步行方向";
  const floor = directions.floor ? `，位於 ${directions.floor}` : "";
  $("mapsHint").textContent = directions.method === "coordinates"
    ? `Google Maps 可能沒有收錄這家店，或在終點顯示鄰近店名。請依店名「${card.name}」${floor}找店。`
    : floor ? `店家${floor}，請核對店名與樓層。` : "";
  renderDiagnostics(directions.hasOrigin ? `${roundOrigin.latitude},${roundOrigin.longitude}` : null);
  $("reviewRestaurantTitle").textContent = `已選擇「${card.name}」${card.real_data ? "" : "（虛構測試餐廳）"}。用餐後可填寫評價。`;
  setRating(3);
  $("commentInput").value = "";
  $("saveToCollectionBtn").classList.remove("is-done");
  showView("review");
}

action("saveToCollectionBtn", async () => {
  if (!visit) return;
  const name = "想再去";
  const collections = await apiFetch("/api/collections");
  const existing = collections.find((item) => item.name === name);
  if (!existing) {
    collections.push(await apiFetch("/api/collections", {
      method: "POST", body: { name, restaurant_ids: [visit.restaurant_id] },
    }));
  } else if (!existing.restaurant_ids.includes(visit.restaurant_id)) {
    await apiFetch(`/api/collections/${encodeURIComponent(existing.id)}`, {
      method: "PATCH", body: { restaurant_ids: [...existing.restaurant_ids, visit.restaurant_id] },
    });
  }
  renderCollections(collections, $("collectionSelect").value);
  $("saveToCollectionBtn").classList.add("is-done");
  notify(`已加入「${name}」集合。`);
});

action("submitReviewBtn", async () => {
  if (!visit) return;
  const next = { visit_id: visit.visit_id, rating: getRating(),
    comment: $("commentInput").value.trim() || null };
  if (pendingReview && JSON.stringify(pendingReview) !== JSON.stringify(next)) {
    throw new Error("上一次評價尚未確認，請以原本的星等與留言重試。");
  }
  pendingReview = next;
  await apiFetch("/api/reviews", { method: "POST", body: pendingReview });
  clearRound();
  showView("filter");
  notify("評價已儲存，之後的推薦會使用此訊號。");
});
action("skipReviewBtn", () => { clearRound(); showView("filter"); });

$("devLogin").classList.toggle("hidden", !config.devMode);
$("diagPanel").classList.toggle("hidden", !diagnosticsEnabled);
renderDiagnostics();
syncWalk("input");
syncBudget();
renderRating();

async function restoreSignIn() {
  if (config.devMode) return;
  $("logoutBtn").textContent = "登出";
  try {
    if (!(await auth.init(config.apiBase))) {
      notify("登入服務尚未設定，請聯絡管理者。", "error");
      return;
    }
  } catch (error) {
    notify(error.message || "無法載入登入模組，請重新整理。", "error");
    return;
  }
  $("googleLoginBtn").disabled = false;
  const session = await auth.session().catch(() => null);
  if (!session) return;
  accountEmail = session.user?.email ?? null;
  $("loginView").classList.add("is-restoring");
  try {
    await run(() => enterApp());
  } finally {
    $("loginView").classList.remove("is-restoring");
  }
}
restoreSignIn();
$("testLocationBtn").classList.toggle("hidden", !config.devMode);
