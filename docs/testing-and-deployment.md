# Testing &amp; Deployment

## Problem

A course project that real classmates use needs releases that are safe to ship and quick to undo,
without a dedicated ops team or a CI budget. Private data (the restaurant catalog, research records,
credentials) must never leak into the image, the repository or the public site.

## Design decisions

| Decision | Reason |
|---|---|
| Deterministic core tests with fixed `now`, seeds and offline fixtures | No network, clock or randomness flakiness; tests run without private assets |
| Tests that need private assets skip with an explicit reason | A fresh clone still runs the suite |
| Real-browser checks with Playwright for the user flows | Drag interactions, links and layouts cannot be verified by unit tests |
| Whitelist-based `.gcloudignore` and `.dockerignore` | Only listed files can reach the build; new files are excluded by default |
| Tagged, no-traffic preview revisions | A release can be accepted at its own URL against production services before users see it |
| Rollback by traffic switch only | Seconds to undo, with no rebuild and no risk of a different image |

## Implementation

### Test layers

| Layer | Tooling | Examples |
|---|---|---|
| Domain | pytest | Filters, warnings, opening hours across midnight, scoring bounds, seeded selection, exposure and chain rules |
| Routing | pytest + offline micro-graphs | Compact-format equivalence, snapping, cutoffs, unreachable components, checksum rejection |
| Repository &amp; API | pytest + FastAPI `TestClient` + mocked Supabase transport | Status codes, error shapes, ownership, idempotent retries, anonymous-session rejection, dev-auth gating |
| Packaging | pytest | Every asset a page references is served and is whitelisted for the container image; `Cache-Control: no-cache` |
| Database | PGlite (Node.js, manual) | RLS policies, RPC grants, idempotency and conflicts in `supabase/tests/` |
| Browser | Playwright scripts (manual) | Full user flow in `tests/frontend_browser.py`; business-link and real-data checks in the private project |

### Local configurations

The repository runs with mock data, straight-line distance and in-memory storage (see the
[README](../README.md#run-locally)). The production features need assets or services that are not
in the repository:

| To enable | You need | Settings |
|---|---|---|
| Walking-network distance | Your own compact graph built with `experiments/` (OSM data, ODbL) | `DISTANCE_METHOD=walking_network`, `WALKING_NETWORK_PATH` |
| Real catalog | A catalog JSON in the app's schema (the team's catalog is not distributed) | `RESTAURANT_DATA_SOURCE=real`, `REAL_CATALOG_PATH` |
| Google sign-in and persistence | Your own Supabase project with the migrations applied and Google OAuth configured | `REPOSITORY_BACKEND=hybrid`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` |

All variables are described in [`.env.example`](../.env.example). No setting needs a Supabase secret key.

### Release pipeline

```mermaid
flowchart LR
    T["Tag vX.Y.Z-rc.N<br>clean working tree"] --> B[Cloud Build<br>from source, whitelisted upload]
    B --> P["Revision with no-traffic flag<br>tag rcN → preview URL"]
    P --> V[Checks + manual acceptance<br>on the preview URL]
    V -->|accepted| S["update-traffic<br>new revision = 100%"]
    S -->|problem| RB["update-traffic<br>previous revision = 100%"]
```

- `scripts/deploy_cloud_run.sh` holds the resource settings:
  - 1 vCPU, 512 MiB, 0–2 instances, startup CPU boost;
  - concurrency 80, 300 s timeout.
- Only the public Supabase URL and publishable key are injected.
- Cost control: scale to zero, at most 2 instances, and a monthly Cloud Run budget alert of NT$150.
- The container runs as a non-root user and serves the frontend and API on port 8000.

### Post-deployment checks

A release check script (kept in the private project) compares the deployed site with the Git tag and
probes access control:

- `/health` returns ok;
- all static files and legal pages are byte-identical to the tag and carry `Cache-Control: no-cache`;
- `/api/public-config` returns only the public URL and publishable key;
- 11 API endpoints return 401 without a session; the development identity header and invalid tokens
  are rejected;
- 26 private paths return 404, including `.env` files, data, source code and `.git`, and path traversal;
- `?dev=1` has no effect on a non-local host;
- Cloud Run build and runtime logs are reviewed for errors.

## Results

Results recorded for release v1.0.0-rc.3 in the original project, with the private assets present:

| Check (RC.3) | Result |
|---|---|
| `pytest`, full local environment | **433 passed** |
| `pytest`, clean checkout of tracked files only | 396 passed, 23 skipped (private catalog, graph or Node.js required) |
| Browser scripts | 3 / 3 passed |
| Mock-data smoke test from a clean checkout | Sign-in, deck, swipe and decision view work; no 4xx/5xx |
| Post-deployment checks (production URL ×2, preview URL) | 60 / 60 each |
| Runtime errors after the traffic switch | 0 |

Release history:

| Version | Date | Highlights |
|---|---|---|
| v1.0.0-rc.1 | 2026-12-09 | First release candidate: Supabase Google sign-in, 753-restaurant catalog, walking network |
| v1.0.0-rc.2 | 2026-12-09 | Google Maps business links; Place-ID walking directions; revalidated static files |
| v1.0.0-rc.3 | 2026-12-13 | Frontend redesign; previewed as a no-traffic revision, accepted, then promoted |

### This repository

This public repository leaves out the private catalog, the walking graph, the Google Maps research
data and the tests that depend on them. Results in a fresh Python 3.13 environment:

| Environment | Result |
|---|---|
| Runtime dependencies (`requirements.txt`, `requirements-routing-runtime.txt`) | 313 passed, 7 skipped |
| Plus offline routing dependencies (`requirements-routing.txt`, OSMnx) | 329 passed, 5 skipped |

The 5 remaining skips need the private restaurant catalog. The SQL contract tests in
`supabase/tests/` need Node.js and PGlite, and `tests/frontend_browser.py` needs Playwright and a
compact walking graph; neither is part of the counts above.

## Limitations

- There is **no CI pipeline**. Tests and browser scripts are run manually before each release.
- Database contract tests run on PGlite rather than a full Supabase stack. Cross-account isolation was also
  verified once against production with two short-lived synthetic accounts, which were deleted afterwards.
- Performance and load have not been measured on Cloud Run beyond startup and functional checks.
