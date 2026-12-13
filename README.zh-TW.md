<p align="center">
  <img src="docs/assets/logo.svg" width="72" height="72" alt="台大吃什麼標誌">
</p>

<h1 align="center">台大吃什麼 · NTU Food Swipe</h1>

<p align="center">
  滑一滑，決定這餐在台大周邊吃什麼。<br>
  依步行距離推薦、理由可解釋，資料不確定時明確標示。
</p>

<p align="center">
  <a href="https://ntu-food-swipe-259872912469.asia-east1.run.app"><b>正式網站</b></a> ·
  <a href="#技術文件">技術文件</a> ·
  <a href="README.md">English</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/swipe-desktop.png" width="68%" alt="桌面版滑卡與候選清單">
  &nbsp;
  <img src="docs/assets/screenshots/swipe-mobile.png" width="24%" alt="手機版滑卡">
</p>

國立臺灣大學「程式設計與網路資料搜集」課程的四人小組期末專案。使用者以 Google 帳號登入，設定用餐時段、步行時間、預算與飲食條件後，左右滑動餐廳卡片；右滑的餐廳進入候選（最多 3 家），並排比較後開啟 Google Maps 步行導航。用餐後的評價會影響之後的推薦。

目前版本為 **v1.0.0-rc.3**，部署於 Google Cloud Run。

> **關於這個 Repository。** 這是正式系統經過整理的工程展示版本，包含原始碼、測試與技術文件。正式網站執行完整產品，使用本組 753 家餐廳的目錄與步行路網；這份目錄、路網與本組的 Google Maps 查證資料**不**包含在此。若要在本機執行所有正式功能，需要自備符合格式的資料與自己的 Supabase 專案。想體驗完整產品，請直接使用[正式網站](https://ntu-food-swipe-259872912469.asia-east1.run.app)。

## 動機

地圖 App 依熱門度與直線距離排序，但台大周邊的步行路線很少是直線，小店的營業時間與價格也常常缺漏。本專案的目標是：

- 以行人路網，只推薦在指定時間內**真的走得到**的餐廳；
- 以**可解釋的規則**做個人化，每張卡片都附推薦理由；
- 每輪推薦保持**多樣性**，同時不丟失使用者偏好；
- 資料不確定時**明確標示**（營業時間、價格、飲食標籤），不猜測。

## 產品

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/assets/screenshots/login-desktop.png" alt="登入頁"><br><sub>Google 登入</sub></td>
    <td width="50%" valign="top"><img src="docs/assets/screenshots/filters-desktop.png" alt="條件設定"><br><sub>時段、步行時間、預算、飲食條件與出發位置</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/assets/screenshots/d-07-decision.png" alt="桌面版決定畫面"><br><sub>比較候選後開啟步行導航</sub></td>
    <td valign="top" align="center"><img src="docs/assets/screenshots/m-05-drag-like.png" width="52%" alt="手機拖曳卡片"><br><sub>手機上拖曳卡片</sub></td>
  </tr>
</table>

- **滑卡**：拖曳時有旋轉、喜歡／略過印章與回彈，也可以用按鈕或 ← / → 鍵；手機上的垂直捲動不會被誤判為滑卡。
- **硬性篩選**：用餐時段、飲食條件、收藏、預算、步行時間，以及現在與預估抵達時是否營業。
- **可解釋的推薦**：每張卡片說明推薦原因，以及哪些資料尚未確認。
- **回饋**：評價、筆記與收藏以使用者為單位保存，並影響之後的推薦。

截圖使用開發模式的測試帳號與固定的台大測試位置；卡片上的餐廳來自本組目錄，與正式網站顯示的內容相同。

## 系統架構

```mermaid
flowchart LR
    U[瀏覽器<br>原生 JavaScript] -- "Google 登入" --> A[Supabase Auth]
    U -- "HTTPS + JWT" --> API

    subgraph CR[Google Cloud Run · 單一容器]
        API[FastAPI 路由] --> REC[推薦流程]
        REC --> F[硬性篩選]
        F --> D[步行路網<br>NetworkX + cKDTree]
        REC --> S[規則評分]
        REC --> SEL[6 + 4 選擇]
        API --> REPO[混合 Repository]
        REPO --> CAT[(餐廳目錄<br>唯讀 JSON 資產)]
    end

    REPO -- "使用者 JWT · RPC" --> DB[(Supabase Postgres<br>RLS)]
    U -. "導航連結" .-> GM[Google Maps URLs]
```

後端逐次向 Supabase 驗證 access token，並以使用者自己的 token 讀寫資料，所以每次查詢都受 Postgres RLS 保護。餐廳目錄與路網以唯讀資產打包在容器內，前端與 API 由同一個網域提供。程式分為 routers → services → repositories 三層，儲存方式可以替換（開發用記憶體、正式用 Supabase），不影響推薦邏輯。

## 核心技術

**推薦演算法。** 每次請求先篩選目錄，再以 `S = 偏好 + 滑卡紀錄 + 自己的評價 + 近期造訪扣分` 評分，選出 6 張排序推薦加最多 4 張探索卡；同一工作階段重複出現會扣分，在其他餐廳足夠時每輪最多一家大型連鎖店。所有權重都是具名常數，分數明細與卡片上的理由一致；隨機數生成器可以注入，測試結果可重現。不使用機器學習或語言模型。
→ [Recommendation engine](docs/recommendation-engine.md)

**步行路網。** 以 OSMnx 離線建立 OpenStreetMap 行人路網並匯出為 compact JSON。執行時以 NetworkX 與 SciPy `cKDTree` 載入，把使用者與餐廳吸附到路網上，每次請求只執行一次 Dijkstra。
→ [Walking network](docs/walking-network.md)

**資料與安全。** Supabase 負責 Google 登入與 Postgres 儲存。所有私人資料表都受 RLS 保護，寫入透過帶冪等事件 ID 的 `SECURITY DEFINER` 函式。部署環境沒有任何管理金鑰。
→ [System architecture](docs/architecture.md)

**前端。** 原生 HTML、CSS 與 JavaScript，搭配小型 token 設計系統、Pointer Events 拖曳物理、手機與桌面各自的版面、載入／錯誤／空結果狀態、鍵盤與螢幕閱讀器支援，以及 iPhone 安全區域處理。版面已在 Chromium 與 WebKit iPhone 模擬中檢查。
→ [Frontend design & UX](docs/frontend-design.md)

## 工程成果

| 項目 | 結果 | 條件 |
|---|---|---|
| 步行距離準確度 | 平均絕對誤差 **220.35 m → 78.46 m（−64.4%）**，直線 Haversine 對比正式步行路網 | 與 Valhalla 參考路線比較 7 條路線；這是參考引擎，不是實地量測 |
| 執行時資源 | 路網檔 **19.97 MiB GraphML → 2.78 MiB compact JSON（−86.1%）**；峰值記憶體中位數 **511.00 → 122.48 MiB**；最短距離完全一致 | 早期研究用路網，在選定正式路網之前；10 個抽樣起點 |
| 正式路網 | 20,019 個節點、56,261 條有向邊；首次載入 **491.80 ms**；100 個目的地 **19.33 ms**（設距離上限時 4.24 ms） | 正式路網，本機量測；批次查詢在暖機後的程序中計時 |
| 推薦多樣性 | 相鄰輪次重複率 **49.6% → 33.9%**，候選池覆蓋率 **73.7% → 90.1%**，個人化分數保留 **93.0%** | 離線模擬：10 輪、3 種使用者，當時為 8 + 2 張 |
| 測試 | **433** 項 pytest 與 **3** 支 Playwright 端對端流程通過 | 原始專案 RC.3，含私人資產 |
| 發布 | 每個版本先以無流量標記版本預覽；回滾只需切換流量，不必重新建置 | Cloud Run，rc.1 → rc.3 |

各項數據的方法與限制見對應的技術文件。

## 測試與部署

- **本 Repository**：只裝執行時相依套件時 313 項通過、7 項略過（加裝離線路網套件後 329 項通過、5 項略過）。略過的測試需要私人目錄或 OSMnx。
- **原始專案**：RC.3 發布前 433 項 pytest 與 3 支 Playwright 瀏覽器流程通過。依賴私人目錄或 Google Maps 查證資料的測試不在此 Repository 中。
- **部署**：Cloud Run 單一容器。每個版本先以無流量標記版本部署，在預覽網址驗收後再切換流量；回滾只需把流量切回前一版。沒有 CI 流程，測試在每次發布前執行。

→ [Testing & deployment](docs/testing-and-deployment.md)

## 技術堆疊

| 層級 | 技術 |
|---|---|
| 前端 | HTML、CSS、原生 JavaScript（不使用框架或建置工具） |
| API | Python 3.13、FastAPI、Pydantic v2、Uvicorn |
| 路網 | 執行時：NetworkX、NumPy、SciPy；OSMnx 與 Overpass 僅用於離線建置 |
| 資料與登入 | Supabase：Postgres、Auth（Google OAuth）、RLS、RPC |
| 部署 | Google Cloud Run、Cloud Build、Artifact Registry |
| 測試 | pytest、Playwright |

## 本機執行

已用 Python 3.13 測試。Repository 只包含測試與開發模式使用的小型**虛構資料**（30 家虛構餐廳與 3 位測試使用者）：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-routing-runtime.txt

# 模擬餐廳、直線距離、記憶體儲存、開發用登入
APP_ENV=development ENABLE_DEV_AUTH=1 python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

開啟 <http://127.0.0.1:8000/?dev=1>，選擇模擬使用者，按「填入台大模擬位置」後即可開始滑卡。測試指令為 `python -m pytest -q`。

這會以虛構資料和直線距離執行介面與推薦演算法，並不是正式環境：

- 步行路網、真實目錄與 Google 登入需要自備資產與 Supabase 專案（格式與設定見 [Testing & deployment](docs/testing-and-deployment.md) 與 [`.env.example`](.env.example)）；
- `frontend/business-links.js`、`frontend/navigation-hints.js` 與 `data/excluded_restaurants.json` 在此是空白佔位檔；正式版由本組的查證資料產生。

預設使用記憶體儲存，不會連線任何資料庫，也不需要 Supabase secret key。

## 限制

- 步行時間是估算。路網沒有完整處理單向步道、門禁與通行限制，也尚未實地走測。
- 753 家餐廳中，496 家有參考價格、145 家有完整每週營業時間，其餘標示為未知。
- 明確的飲食標籤很少，所以飲食篩選的結果通常不多。
- 效能數據除特別說明外，都是在本機 macOS 量測。

## 資料來源與標示

- 地圖與步行路網資料 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)，依 ODbL 授權。
- 餐廳目錄以 OpenStreetMap 為基礎，加上本組整理的公開資訊（價格、餐別、營業時間）；部分透過 AI 輔助的網路搜集取得，每筆都記錄來源。目錄、研究紀錄與 Google Maps 店家連結**不**包含在這個 Repository。
- 導航透過公開的 Google Maps URLs 開啟；正式環境沒有使用任何 Google Maps Platform API。

## 團隊

本專案由四人小組合作完成，為課程期末專案。

| 成員 | 負責內容 |
|---|---|
| [roger-afk802](https://github.com/roger-afk802) | 系統架構、後端開發、推薦演算法、步行路網、系統整合、前端改版、測試及雲端部署 |
| Member 2 | 前端設計與開發 |
| Member 3 | 資料庫管理與資料處理 |
| Member 4 | 書面報告、簡報及影片製作 |

## AI 輔助開發

開發過程使用 Codex 與 Claude Code 作為程式輔助工具，用於撰寫與重構程式、撰寫測試與文件，以及檢查變更。產出都經過測試套件、上述實驗與人工驗收確認後才發布。產品本身不使用機器學習或大型語言模型。

## 技術文件

| 文件 | 內容 |
|---|---|
| [System architecture](docs/architecture.md) | 元件、請求流程、資料模型、安全邊界 |
| [Recommendation engine](docs/recommendation-engine.md) | 篩選、評分、選擇與多樣性實驗 |
| [Walking network](docs/walking-network.md) | 路網建置流程、準確度、記憶體與延遲 |
| [Frontend design & UX](docs/frontend-design.md) | 設計系統、滑卡互動、響應式版面 |
| [Testing & deployment](docs/testing-and-deployment.md) | 測試策略、發布流程、回滾 |

完整的開發紀錄（規格、實驗紀錄與版本紀錄）保存在本組的私人專案 Repository。

## 授權

尚未選定開源授權。著作權由作者保留。
