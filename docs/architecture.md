# System Architecture

## Problem

The app has to combine three kinds of data with different owners and lifetimes:

- a restaurant catalog that the team curates and that changes only at release time;
- a pedestrian graph built offline from OpenStreetMap;
- private, per-user history (preferences, swipes, visits, reviews, collections) that must survive
  restarts and stay isolated between accounts.

It also has to run cheaply on a student budget, scale to zero, and be easy to roll back during the
demo period.

## Design decisions

| Decision | Reason |
|---|---|
| One FastAPI container serves both the API and the static frontend | Same origin means no CORS in production, one deployment unit and one rollback switch |
| Layered code: `routers` → `services` → `repositories`, with Pydantic `schemas` | Services receive data as arguments and never read JSON or the database, so the recommendation logic is testable without I/O |
| Catalog and graph as read-only container assets; user data in Supabase | The catalog is not licensed for redistribution, and recommendations need fast in-process access to all restaurants. User data needs durability and row-level security |
| The API calls Supabase with the **user's** token, not a service key | Postgres RLS enforces ownership on every query; the deployment holds no admin credential |
| Repository interface with three backends (`memory`, `supabase`, `hybrid`) | Local development and tests run entirely on mock data; storage can change without touching services |

## Implementation

```mermaid
flowchart TB
    subgraph Client
        UI[index.html + app.js<br>design-system.css]
    end

    subgraph Container[Cloud Run container]
        direction TB
        R1[routers/api.py<br>routers/health.py<br>routers/pages.py]
        DEP[dependencies.py<br>auth · repository · provider · clock]
        SV[services/<br>filtering · distance_provider · walking_network<br>scoring · selection · recommender]
        RP[repositories/<br>memory · real catalog · supabase]
        ST["StaticFiles<br>Cache-Control: no-cache"]
        AS[("/assets<br>catalog JSON · compact graph")]
    end

    subgraph Supabase
        AU[Auth · Google OAuth]
        PG[(Postgres + RLS<br>8 tables · RPCs)]
    end

    UI -->|"/api/* with Bearer JWT"| R1
    UI -->|"/, /app.js, /privacy"| ST
    R1 --> DEP --> SV
    DEP --> RP
    RP --> AS
    RP -->|"/auth/v1/user"| AU
    RP -->|PostgREST + RPC with user JWT| PG
    SV -.->|graph, cKDTree| AS
```

### Request flow: `POST /api/recommendations`

1. `get_current_user` resolves the caller. In `supabase`/`hybrid` mode it verifies the bearer token
   with Supabase (`/auth/v1/user`) and rejects anonymous sessions. Development mock identities
   (`X-Dev-User-Id`) are accepted only when `APP_ENV=development` **and** `ENABLE_DEV_AUTH=1`.
2. The repository loads the user's preferences and history through the user's token.
3. On the first authorized catalog request per process, the hybrid repository compares the set of
   catalog IDs with the published IDs in Supabase and returns 503 if they differ. This prevents
   recommending restaurants that history records cannot reference.
4. `recommend_restaurants` runs filtering → scoring → selection on in-memory data with a caller-provided
   timezone-aware `now`.
5. Errors are mapped to a fixed JSON shape (`{"error": {"code", "message"}}`). Internal exceptions are
   logged server-side and never echoed to the client.

### Data model

Eight tables in [`supabase/migrations`](../supabase/migrations): `restaurants`, `profiles`,
`user_preferences`, `swipe_records`, `visits`, `reviews`, `collections`, `collection_restaurants`.

- Private tables allow `SELECT` only where the owner equals `auth.uid()`. Direct writes use
  `WITH CHECK`; collection members are tied to their parent collection's owner through composite
  foreign keys.
- Swipes, visit selections and reviews are written only through `SECURITY DEFINER` RPCs with an empty
  `search_path`. The owner comes from `auth.uid()`. A repeated event ID with the same payload returns
  the original row; a different payload returns a conflict.
- The restaurant table exposes published rows and explicit columns only. Removing a restaurant
  unpublishes it, so its UUID and history remain valid.

### Configuration

[`config.py`](../config.py) validates settings at startup:

- `hybrid` requires `DISTANCE_METHOD=walking_network` and both asset paths.
- `SUPABASE_URL` must be HTTPS without credentials.
- `CORS_ORIGINS` must list explicit origins.

[`.env.example`](../.env.example) documents every variable.

## Validation

- API contract tests cover status codes, error shapes, idempotent retries and ownership checks
  (`tests/test_api.py`, `tests/test_supabase_repository.py`).
- Configuration tests check that production settings reject the development header and that
  `hybrid` refuses to start without its assets.
- SQL contract tests (`supabase/tests/`) exercise RLS, RPC permissions and idempotency on an
  in-memory Postgres (PGlite). They need Node.js and are run manually.
- After each deployment, a scripted check confirms that:
  - every API returns 401 without a token;
  - the development header and invalid tokens are rejected;
  - 26 private paths return 404;
  - the deployed static files match the Git tag byte for byte.

## Results

- Production runs as one container: 1 vCPU, 512 MiB, scaling between 0 and 2 instances.
- The deployment's environment has three variables: the public Supabase URL, the publishable key and
  `GOOGLE_PLACES_ENABLED=0`. It contains no secret key.
- The same codebase runs locally with mock data and no external services.

## Limitations

- `/docs`, `/redoc` and `/openapi.json` are public. They expose the API schema only, with no data or
  keys.
- The catalog/Supabase ID check runs once per process; changing either side requires a restart.
- In-memory mode keeps writes for one process only and is meant for development.
