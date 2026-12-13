<p align="center">
  <img src="docs/assets/logo.svg" width="72" height="72" alt="NTU Food Swipe logo">
</p>

<h1 align="center">NTU Food Swipe · 台大吃什麼</h1>

<p align="center">
  Swipe to decide where to eat near National Taiwan University.<br>
  Walking-distance-aware, explainable restaurant recommendations that say when data is unknown.
</p>

<p align="center">
  <a href="https://ntu-food-swipe-259872912469.asia-east1.run.app"><b>Live site</b></a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="README.zh-TW.md">繁體中文</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/swipe-desktop.png" width="68%" alt="Desktop swipe view with the candidate list">
  &nbsp;
  <img src="docs/assets/screenshots/swipe-mobile.png" width="24%" alt="Mobile swipe view">
</p>

NTU Food Swipe is a four-person team project for the National Taiwan University course
*Programming and Web Data Collection* (程式設計與網路資料搜集). Users sign in with Google, set a
meal period, walking time, budget and dietary needs, and swipe through restaurant cards. Right swipes
build a shortlist of up to three, which the app compares side by side before opening walking
directions in Google Maps. A rating after the meal shapes later recommendations.

The current release is **v1.0.0-rc.3**, running on Google Cloud Run.

> **About this repository.** This is a curated engineering showcase of the production system: its
> source code, tests and technical documentation. The live site runs the full product with the
> team's 753-restaurant catalog and the walking graph; that catalog, the graph and the team's Google
> Maps research data are **not** included here. Running every production feature locally needs your
> own data in the documented format and your own Supabase project. To try the complete product, use
> the [live site](https://ntu-food-swipe-259872912469.asia-east1.run.app).

## Why

Map apps rank by popularity and straight-line distance. Around NTU, walking routes are rarely
straight, and opening hours or prices for small shops are often missing. The project set out to:

- recommend only restaurants a user can **actually walk to** in the chosen time, using a pedestrian graph;
- personalize with **explainable rules**, with the reason shown on each card;
- keep each round **varied** without discarding the user's preferences;
- **label unknown data** (opening hours, prices, dietary tags) instead of guessing.

## Product

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/assets/screenshots/login-desktop.png" alt="Sign-in page"><br><sub>Sign in with Google</sub></td>
    <td width="50%" valign="top"><img src="docs/assets/screenshots/filters-desktop.png" alt="Filter page"><br><sub>Meal period, walking time, budget, dietary tags, start location</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/assets/screenshots/d-07-decision.png" alt="Decision view on desktop"><br><sub>Compare the shortlist, then open walking directions</sub></td>
    <td valign="top" align="center"><img src="docs/assets/screenshots/m-05-drag-like.png" width="52%" alt="Dragging a card on a phone"><br><sub>Dragging a card on a phone</sub></td>
  </tr>
</table>

- **Swipe deck**: drag with rotation, like/pass stamps and spring-back, or use buttons and ← / → keys.
  Vertical scrolling on a phone is never read as a swipe.
- **Hard filters**: meal period, dietary needs, collections, budget, walking time, and opening status
  now and at the estimated arrival time.
- **Explained recommendations**: each card states why it was chosen and which data is unconfirmed.
- **Feedback loop**: ratings, notes and collections are stored per user and affect later rounds.

Screenshots use development test accounts and a fixed NTU test location. The restaurant cards show
entries from the team's catalog as they appear on the live site.

## Architecture

```mermaid
flowchart LR
    U[Browser<br>vanilla JS] -- "Google sign-in" --> A[Supabase Auth]
    U -- "HTTPS + JWT" --> API

    subgraph CR[Google Cloud Run · one container]
        API[FastAPI routers] --> REC[Recommender]
        REC --> F[Hard filters]
        F --> D[Walking network<br>NetworkX + cKDTree]
        REC --> S[Rule-based scoring]
        REC --> SEL[6 + 4 selection]
        API --> REPO[Hybrid repository]
        REPO --> CAT[(Restaurant catalog<br>read-only JSON asset)]
    end

    REPO -- "user's JWT · RPC" --> DB[(Supabase Postgres<br>RLS)]
    U -. "directions link" .-> GM[Google Maps URLs]
```

FastAPI verifies each Supabase access token and reads user data with that token, so Postgres
row-level security applies to every query. The catalog and walking graph ship inside the container
as read-only assets; the static frontend is served from the same origin. Code is layered as routers →
services → repositories, so storage can be swapped (in-memory for development, Supabase in
production) without touching the recommendation logic.

## Core technology

**Recommendation engine.** Each request filters the catalog, scores the survivors with
`S = preference + swipe history + own rating + recent-visit penalty`, and selects 6 ranked cards plus
up to 4 exploration cards, with a session exposure penalty and at most one major chain per deck when
enough other restaurants qualify. Every weight is a named constant, the score breakdown matches the reasons
shown on the card, and randomness comes from an injectable `random.Random`, so tests are reproducible.
No machine learning or language model is involved.
→ [Recommendation engine](docs/recommendation-engine.md)

**Walking network.** An OpenStreetMap pedestrian graph is built offline with OSMnx and exported to a
compact JSON file. At runtime the app loads it with NetworkX and a SciPy `cKDTree`, snaps the user and
restaurants to the graph and runs one Dijkstra search per request.
→ [Walking network](docs/walking-network.md)

**Data and security.** Supabase handles Google sign-in and Postgres storage. Every private table is
protected by RLS, and writes go through `SECURITY DEFINER` functions with idempotent event IDs. The
deployment holds no admin key.
→ [System architecture](docs/architecture.md)

**Frontend.** Plain HTML, CSS and JavaScript with a small token-based design system, Pointer Events
drag physics, separate phone and desktop layouts, loading, error and empty states, keyboard and
screen-reader support, and iPhone safe-area handling. Layouts were checked in Chromium and in WebKit
iPhone emulation.
→ [Frontend design & UX](docs/frontend-design.md)

## Engineering results

| Area | Result | Setting |
|---|---|---|
| Walking accuracy | Mean absolute error **220.35 m → 78.46 m (−64.4%)**, straight-line Haversine vs the production walking graph | 7 routes compared with Valhalla reference routes; a reference engine, not field measurements |
| Runtime footprint | Graph file **19.97 MiB GraphML → 2.78 MiB compact JSON (−86.1%)**; median peak memory **511.00 → 122.48 MiB**; identical shortest-path distances | Early research graph, before the production graph was chosen; 10 sampled origins |
| Production graph | 20,019 nodes, 56,261 directed edges; first load **491.80 ms**; 100 destinations in **19.33 ms** (4.24 ms with a distance cutoff) | Production graph on a local machine; batch timed in a warm process |
| Deck variety | Adjacent-round repeats **49.6% → 33.9%**, pool coverage **73.7% → 90.1%**, **93.0%** of the personal score kept | Offline simulation: 10 rounds, 3 user profiles, earlier 8 + 2 deck |
| Tests | **433** pytest tests and **3** Playwright end-to-end flows passed | Original project at rc.3, with the private assets |
| Releases | Each release is previewed on a no-traffic tagged revision; rollback is a traffic switch with no rebuild | Cloud Run, rc.1 → rc.3 |

Method and limits for each figure are in the linked documents.

## Testing and deployment

- **This repository**: 313 tests pass and 7 skip with the runtime dependencies (329 pass and 5 skip
  with the offline routing dependencies). The skipped tests need the private catalog or OSMnx.
- **Original project**: 433 pytest tests and 3 Playwright browser flows passed before release rc.3.
  Tests that depend on the private catalog or Google Maps research data are not included here.
- **Deployment**: one container on Cloud Run. Each release is first deployed as a no-traffic tagged
  revision, accepted on its preview URL, then promoted; rollback switches traffic back to the
  previous revision. There is no CI pipeline; tests are run before each release.

→ [Testing & deployment](docs/testing-and-deployment.md)

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | HTML, CSS, vanilla JavaScript (no framework or build step) |
| API | Python 3.13, FastAPI, Pydantic v2, Uvicorn |
| Routing | NetworkX, NumPy, SciPy at runtime; OSMnx and Overpass offline only |
| Data & auth | Supabase: Postgres, Auth (Google OAuth), RLS, RPC |
| Hosting | Google Cloud Run, Cloud Build, Artifact Registry |
| Testing | pytest, Playwright |

## Run locally

Tested with Python 3.13. The repository includes small **synthetic fixtures** (30 fictional
restaurants and three test users) used by the tests and the development mode:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-routing-runtime.txt

# Mock restaurants, straight-line distance, in-memory storage, development sign-in
APP_ENV=development ENABLE_DEV_AUTH=1 python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/?dev=1>, pick a mock user, choose **填入台大模擬位置** (fill in the NTU test
location) and start swiping. Run the tests with `python -m pytest -q`.

This runs the interface and the recommendation engine on the fixtures, with straight-line distance.
It is not the production setup:

- the walking graph, the real catalog and Google sign-in need your own assets and Supabase project
  (formats and settings in [Testing & deployment](docs/testing-and-deployment.md) and
  [`.env.example`](.env.example));
- `frontend/business-links.js`, `frontend/navigation-hints.js` and `data/excluded_restaurants.json`
  are empty stubs here; in production they are generated from the team's research data.

By default the app uses in-memory storage and never connects to a database. It never needs a
Supabase secret key.

## Limitations

- Walking times are estimates. The graph does not fully model one-way footpaths, gates or access
  restrictions, and no on-site walking validation has been done.
- 496 of 753 restaurants have a reference price and 145 have complete weekly hours; the rest are
  labeled as unknown.
- Explicit dietary labels are sparse, so dietary filters return few restaurants.
- Performance figures come from local macOS measurements unless stated otherwise.

## Data sources and attribution

- Map and walking-network data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
  under the Open Database License (ODbL).
- The restaurant catalog combines OpenStreetMap entries with public information the team collected
  (prices, meal periods, opening hours), partly with AI-assisted web research, each item recorded with
  its source. The catalog, its research records and the Google Maps business links are **not**
  included in this repository.
- Directions open in Google Maps through public Maps URLs. No Google Maps Platform API is used in
  production.

## Team

NTU Food Swipe was built by a four-person team as a course final project.

| Member | Responsibilities |
|---|---|
| [roger-afk802](https://github.com/roger-afk802) | System architecture, backend, recommendation engine, walking network, system integration, frontend redesign, testing and cloud deployment |
| Member 2 | Frontend design and development |
| Member 3 | Database management and data processing |
| Member 4 | Written report, presentation and video |

## AI-assisted development

Codex and Claude Code were used as coding assistants: drafting and refactoring code, writing tests
and documentation, and reviewing changes. Their output was checked with the test suite, the
experiments described above and manual acceptance testing before each release. The product itself
does not use machine learning or large language models.

## Documentation

| Document | Content |
|---|---|
| [System architecture](docs/architecture.md) | Components, request flow, data model, security boundaries |
| [Recommendation engine](docs/recommendation-engine.md) | Filters, scoring, selection, diversity experiment |
| [Walking network](docs/walking-network.md) | Graph pipeline, accuracy, memory and latency |
| [Frontend design & UX](docs/frontend-design.md) | Design system, swipe interaction, responsive layouts |
| [Testing & deployment](docs/testing-and-deployment.md) | Test strategy, release process, rollback |

The full development records (specifications, experiment logs and release notes) are kept in the
team's private project repository.

## License

No open-source license has been chosen yet. All rights reserved by the authors.
