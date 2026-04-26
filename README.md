# TakeMeForAWalk

A walking and multimodal route suggestion application for the North West of England. The system generates personalised circular or one-way walking routes enriched with points of interest, and integrates live public transit data to produce door-to-door multimodal journeys across Greater Manchester, Merseyside, and Cheshire.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Architecture](#2-architecture)
3. [Key Algorithms & Design Decisions](#3-key-algorithms--design-decisions)
4. [Tech Stack & Requirements](#4-tech-stack--requirements)
5. [Setup Guide](#5-setup-guide)
6. [Environment Variables](#6-environment-variables)
7. [API Reference](#7-api-reference)

---

## 1. Project Overview

TakeMeForAWalk allows a user to enter a starting location and a desired walk duration and receive a set of curated, geometrically diverse circular walking routes. Routes are scored and diversified using graph-theoretic techniques, enriched with nearby points of interest (pubs, cafés, parks, museums, and more), and optionally extended with public transport legs for multimodal journeys.

**Core features:**

- Circular walking route generation with configurable duration and distance
- Natural language route discovery ("find me a walk near a canal with a pub")
- Multimodal routing combining bidirectional A\* walking legs with CSA-based transit routing
- POI scoring with bell-curve distance rewards, real-time opening hours, and session-based deduplication
- Route history and saved routes for authenticated users (JWT)
- Regional coverage: Greater Manchester, Merseyside, and Cheshire

---

## 2. Architecture

The system is composed of two layers: a Dockerised backend (Django, PostgreSQL, Redis) and a locally-run React frontend.

```
┌─────────────────────────────────────┐
│           React Frontend            │
│   Leaflet maps · JWT auth · Vite    │
│         localhost:5173              │
└────────────────┬────────────────────┘
                 │ HTTP / REST
┌────────────────▼────────────────────┐
│       Django REST Framework         │
│     api · pois · transit apps       │
│         localhost:8000              │
│                                     │
│  ┌──────────────┐  ┌─────────────┐  │
│  │  Graph Cache │  │  CSA Cache  │  │
│  │  per-region  │  │query-scoped │  │
│  │  DiGraph +   │  │ connections │  │
│  │  KDTree      │  └─────────────┘  │
│  └──────────────┘                   │
└──────────┬──────────────┬───────────┘
           │              │
┌──────────▼──────┐  ┌────▼─────────────┐
│  PostgreSQL     │  │      Redis        │
│  + PostGIS      │  │  Route / POI /    │
│                 │  │  default caches   │
│  GTFS tables    │  └──────────────────┘
│  POI table      │
│  Route history  │
└─────────────────┘
```

### Django Apps

| App | Responsibility |
|-----|----------------|
| `api` | Route suggestion, multimodal routing, directions, discovery, route history and saved routes |
| `pois` | POI model, Overpass API provider, tile-based spatial cache, opening hours parsing |
| `transit` | GTFS models (stops, trips, stop times, service calendar), transit viewsets |

### Data Flow — Walking Route Suggestion

1. Client sends `lat`, `lon`, and `time_min` to `/api/routes/suggest`.
2. `detect_region()` resolves the coordinate to a named geographic region.
3. The per-region simplified `DiGraph` is returned from the in-memory cache (or loaded from pickle on cold start).
4. Bidirectional A\* identifies midpoint candidates; compass-sector angular sampling ensures the returned routes head in meaningfully different directions.
5. Outbound and return legs are computed with `nx.subgraph_view` edge filtering to enforce path diversity on the return leg.
6. Fréchet distance filtering removes near-duplicate routes from the candidate set.
7. POIs within the route corridor are fetched from PostGIS, scored, and attached to each route.
8. Results are returned as GeoJSON-compatible JSON.

### Data Flow — Multimodal Suggestion

1. Client sends origin coordinates, time budget, and preferred transit modes.
2. Nearby transit stops are found via tile-indexed `DWithin` queries with mode-diverse candidate selection (up to 2 stops per mode: bus, tram, train).
3. `build_connections()` loads GTFS stop times filtered to a spatial bounding box and a 3-hour time window, reducing the CSA array by approximately 80%.
4. `csa_earliest_arrival()` runs the Connection Scan Algorithm with bisect-based start indexing and footpath transfer support.
5. Walking legs to and from stops are computed with bidirectional A\*.
6. Results are deduplicated by `(route_short_name, dest_stop_name)` and returned.

---

## 3. Key Algorithms & Design Decisions

### Bidirectional A\*

All walking pathfinding uses a custom bidirectional A\* implementation (`graph.py: bidirectional_astar_path`). Two simultaneous searches run — one forward from the origin, one backward from the target — and terminate when their frontiers meet. This explores approximately O(√N) nodes instead of O(N) for standard A\*, giving a meaningful speedup on the large Manchester street network. The termination condition follows Pohl (1971): the search halts when the best complete path found is no greater than the sum of the minimum f-scores in both open sets, guaranteeing the optimal path is returned.

The backward search also contributes to route diversity: because it approaches the source from a different direction, the meeting point tends to fall on different streets than the forward outbound path, naturally producing a varied return leg for loop generation.

### Route Diversity (Fréchet Distance)

Candidate routes are filtered using discrete Fréchet distance to ensure the returned set is geometrically diverse. Routes with Fréchet similarity above a configured threshold are rejected in favour of the next best candidate, preventing the algorithm from returning multiple routes that trace the same streets. The return leg additionally uses `nx.subgraph_view` to exclude edges used in the outbound leg, enforcing path separation at the graph level rather than relying on post-hoc filtering alone.

### Connection Scan Algorithm (CSA)

Transit routing uses CSA over a sorted array of GTFS connections. Four optimisations are applied over the baseline algorithm:

- **Time-window filtering**: only connections within a 3-hour window from the requested departure are loaded, reducing the connection array by ~80%.
- **Spatial scoping**: tile-based pre-filtering restricts connections to stops within a bounding box around the origin–destination corridor, eliminating geographically irrelevant parts of the network.
- **Bisect start index**: `bisect.bisect_left` skips the already-departed prefix of the sorted connection array in O(log C) rather than O(C).
- **Footpath transfers**: walking connections between nearby stops (pre-computed as `TransferConnection` records) enable multi-hop journeys with realistic interchange times.

### Spatial Indexing

The walking graph uses a scipy `KDTree` over node coordinates for O(log n) nearest-node lookup. Both the POI table and the transit stop table use a tile-based pre-filter (B-tree index on `tile_id`) to reduce the candidate set before the PostGIS `ST_DWithin` geography check.

### POI Scoring

POIs are scored against user preferences using a composite function that includes: category match, attribute alignment, a bell-curve distance reward (peaking at the route midpoint), opening hours status (open now scores 10, closed scores 2, unknown scores 5), star rating, and a name-presence check. Session-based deduplication (`seen_poi_ids`) prevents the same POI appearing across multiple suggestions in a single session.

---

## 4. Tech Stack & Requirements

### System Requirements

| Requirement | Version | Notes |
|-------------|---------|-------|
| Docker | 24+ | Required — runs backend, database, and Redis |
| Docker Compose | v2+ | Included with Docker Desktop; `compose` plugin on Linux |
| Node.js | 18+ | Required for the frontend only |
| npm | 9+ | Included with Node.js |

No other dependencies need to be installed manually. All Python packages, PostGIS extensions, GDAL, and GEOS are bundled inside the Docker image.

### Backend

| Component | Technology |
|-----------|------------|
| Web framework | Django 4 + Django REST Framework |
| Database | PostgreSQL 15 + PostGIS 3 |
| Graph engine | NetworkX + OSMnx |
| Spatial runtime | GeoDjango, GEOS, GDAL (inside Docker) |
| Cache | Redis 7 via django-redis |
| Authentication | JWT via djangorestframework-simplejwt |
| WSGI server | Gunicorn |

### Frontend

| Component | Technology |
|-----------|------------|
| Framework | React 18 |
| Maps | Leaflet + react-leaflet |
| Build tool | Vite |
| HTTP | Axios + fetch |

---

## 5. Setup Guide

> All required files — walking graph files, the database dump containing GTFS and enriched POI data, and the frontend source — are included in the submission archive.

---

### Step 1 — Unzip the archive and configure environment

```bash
unzip takemeforawalk.zip
cd takemeforawalk
cp .env.example .env
```

The default values in `.env` work for local development. You may optionally set a custom secret key:

```env
DJANGO_SECRET_KEY=change-me-to-something-secret
```

See [Section 6](#6-environment-variables) for all available variables.

---
### Step 2 — Building the walking graphs 

If the GraphML files are not present in `backend/data/`, they can be built
from OpenStreetMap data using the included management command. The containers
must be running (`docker compose -f docker-compose.dev.yml up --build`) before
running these commands.

**Greater Manchester** (~5–10 minutes):
```bash
docker compose -f docker-compose.dev.yml exec backend \
  python manage.py build_walk_graph \
  --bbox -2.75,53.33,-1.90,53.67 \
  --output walk_greater_manchester.graphml
```

**Merseyside** (~3–5 minutes):
```bash
docker compose -f docker-compose.dev.yml exec backend \
  python manage.py build_walk_graph \
  --bbox -3.15,53.30,-2.75,53.55 \
  --output walk_merseyside.graphml
```

**Cheshire** (~3–5 minutes):
```bash
docker compose -f docker-compose.dev.yml exec backend \
  python manage.py build_walk_graph \
  --bbox -2.95,53.00,-2.00,53.40 \
  --output walk_cheshire.graphml
```

Each graph is saved directly to `backend/data/` inside the container (which is
volume-mounted from your host). On first request the backend automatically
builds a pickle cache from each GraphML file — Greater Manchester takes
approximately 60–90 seconds on cold start, subsequent starts load in under
1 second.


---

### Step 3 — Start the backend

```bash
docker compose -f docker-compose.dev.yml up --build
```

This starts three containers:

| Container | Service | External port |
|-----------|---------|---------------|
| `backend` | Django / Gunicorn | 8000 |
| `db` | PostgreSQL + PostGIS | — (internal only) |
| `redis` | Redis | — (internal only) |

On first run, Django automatically applies all database migrations, then preloads the Greater Manchester walking graph into memory. Allow 1–2 minutes on cold start before the API is fully ready.

To confirm it is running:

```bash
curl "http://localhost:8000/api/routes/suggest?lat=53.4808&lon=-2.2374&time_min=30"
```

A JSON response with route suggestions indicates the backend is ready.

---

### Step 4 — Restore the database dump

The archive includes a database dump at `backend/data/db_dump.sql` containing all GTFS transit data and the enriched POI dataset. Restore it with the containers running:

```bash
docker compose -f docker-compose.dev.yml exec -T db \
  psql -U postgres routes < backend/data/db_dump.sql
```

This populates:

- **GTFS tables** — agencies, stops, routes, trips, stop times, service calendars, and pre-computed transfer connections for Greater Manchester, Merseyside and Cheshire
- **POI table** — including records manually enriched with ratings, opening hours, phone numbers, and website data; these fields are not regenerated automatically by the Overpass provider

This step is required for transit routing to function. The restore takes approximately 2–5 minutes.

---

### Step 5 — Start the frontend

Open a new terminal:

```bash
cd frontend
npm install
npm run dev
```

The application is available at **[http://localhost:5173](http://localhost:5173)**.

The Vite dev server proxies all `/api`, `/pois`, and `/transit` requests to `http://localhost:8000` automatically — no additional network or CORS configuration is needed.

---

### Step 6 — Create an admin user (optional)

To access the Django admin panel at `http://localhost:8000/admin`:

```bash
docker compose -f docker-compose.dev.yml exec backend \
  python manage.py createsuperuser
```

---

### Stopping the project

```bash
# Stop containers, preserve the database volume
docker compose -f docker-compose.dev.yml down

# Stop and remove everything including the database
docker compose -f docker-compose.dev.yml down -v
```

---

### Setup summary

| Step | Action | Required |
|------|--------|---------|
| 1 | Unzip archive and copy `.env.example` to `.env` | ✅ |
| 2 | Confirm GraphML files exist in `backend/data/` | ✅ |
| 3 | `docker compose -f docker-compose.dev.yml up --build` | ✅ |
| 4 | `psql -U postgres routes < backend/data/db_dump.sql` | ✅ |
| 5 | `cd frontend && npm install && npm run dev` | ✅ |
| 6 | `manage.py createsuperuser` | Optional |

---

## 6. Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DJANGO_SECRET_KEY` | `dev-not-secret` | Set to a long random string for any shared environment |
| `DJANGO_DEBUG` | `1` | Set to `0` in production |
| `DATABASE_URL` | `postgres://postgres:postgres@db:5432/routes` | PostgreSQL connection string — default works with Docker Compose |
| `REDIS_URL` | `redis://redis:6379/1` | Redis connection string — default works with Docker Compose |
| `GOOGLE_PLACES_API_KEY` | — | Optional. Enables on-demand enrichment of new POIs with ratings, opening hours, and contact details |
| `DJANGO_ALLOWED_HOSTS` | `*` | Comma-separated list of permitted hostnames |

---

## 7. API Reference

### Walking Routes

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/routes/suggest` | Generate circular walking route suggestions |
| `GET` | `/api/routes/directions/` | Turn-by-turn directions for a given route |
| `POST` | `/api/routes/discover/` | Natural language route discovery |

### Multimodal & Transit

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/routes/multimodal-suggest/` | Walking + transit route suggestions from a single origin |
| `POST` | `/transit/multimodal/` | Point-to-point journey planner (walking and transit legs) |
| `GET` | `/transit/stops/` | List and filter transit stops |
| `GET` | `/transit/stops/{id}/next/` | Next departures from a given stop |

### Points of Interest

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/pois/near` | POIs near a coordinate |
| `POST` | `/pois/along-route` | POIs within the corridor of a given route |

### Authentication & History

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/auth/register/` | Register a new user account |
| `POST` | `/api/auth/login/` | Obtain JWT access and refresh tokens |
| `POST` | `/api/auth/refresh/` | Exchange a refresh token for a new access token |
| `GET` | `/api/history/` | Authenticated user's route history |
| `GET` | `/api/history/saved/` | Authenticated user's saved routes |

---

