# Fuel Route Optimizer

A Django API that takes a start and finish location in the USA and returns:
- the driving route on a map,
- the cheapest places to refuel along it (500-mile range, 10 mpg, prices from the provided OPIS truck-stop file),
- the total fuel cost.

![New York to Los Angeles: 6 fuel stops, $705.07](docs/map-new-york-los-angeles.png)

| | |
|---|---|
| **Routing API calls per request** | **1** for a new route, **0** when repeated (cached). Typed addresses add one geocoding call each. |
| **Latency** | ~0.2–1.4 s on a cold route (almost all of it is the routing API); **~10–20 ms** warm |
| **Fuel optimisation** | Exact dynamic programme, verified against an LP solver and brute force |
| **Stack** | Python 3.15 · Django 6.1 · DRF 3.18 · PostgreSQL 19 · Redis 8 · uv · Docker Compose |
| **Tests** | 213 tests (pytest + hypothesis), ~4 s, 99.8 % branch coverage (gate: 95 %) |

---

## Quick start

### Docker (recommended)

```bash
docker compose up --build
```

This starts PostgreSQL, Redis and the API on gunicorn. On boot the container:
1. waits for the database and runs the migrations;
2. loads the bundled data: 36,915 gazetteer places and 6,738 fuel stations, in about 2 s. The load is skipped when the files haven't changed.

Then open:

| URL | What |
|---|---|
| http://localhost:8000/ | Interactive map: type two cities and press **Plan route** |
| http://localhost:8000/api/v1/route/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA | JSON API |
| http://localhost:8000/api/docs/ | Swagger UI (OpenAPI 3) |
| http://localhost:8000/api/health/ | Health check |

To run the test suite against real Postgres inside Docker:

```bash
docker compose --profile test run --rm --build tests
```

### Local with uv

```bash
uv sync                                    # Python 3.15 + locked dependencies
cp .env.example .env                       # optional; defaults are SQLite + in-memory cache
uv run python manage.py migrate
uv run python manage.py load_places        # offline gazetteer (GeoNames subset)
uv run python manage.py load_fuel_stations # the provided CSV, deduplicated and geocoded
uv run python manage.py runserver
uv run pytest                              # tests + coverage report
```

### Postman

Import `postman/fuel-route-optimizer.postman_collection.json`. It contains:
- happy paths: cross-country trips, a POST body, coordinates, a street address, `stop_penalty=0`, a half tank;
- every error case;
- ops endpoints.

For a successful plan, open the response's **Visualize** tab to see the route and numbered fuel stops on a Leaflet map.

---

## API

`GET /api/v1/route/?start=…&finish=…` or `POST /api/v1/route/` with a JSON body.

| Parameter | Default | Meaning |
|---|---|---|
| `start`, `finish` | required | A US location: `"City, ST"`, `"City, State"`, `"lat,lon"` or a street address/ZIP |
| `start_fuel` | `1.0` | Fuel in the tank at departure, as a fraction of a full tank |
| `stop_penalty` | `10` | Dollars a stop must save to be worth making. `0` = absolutely cheapest bill (see [below](#the-optimiser)) |
| `corridor_miles` | `5` | Maximum distance from the route for a station to be considered |

```jsonc
// GET /api/v1/route/?start=New York, NY&finish=Los Angeles, CA   (abridged)
{
  "start":   {"query": "New York, NY", "label": "New York, NY", "latitude": 40.71427, "longitude": -74.00597, "source": "gazetteer"},
  "finish":  {"query": "Los Angeles, CA", "label": "Los Angeles, CA", "latitude": 34.05223, "longitude": -118.24368, "source": "gazetteer"},
  "vehicle": {"range_miles": 500.0, "mpg": 10.0, "tank_gallons": 50.0},
  "options": {"start_fuel": 1.0, "stop_penalty": 10.0, "corridor_miles": 5.0},
  "route":   {"distance_miles": 2793.9, "duration_hours": 49.73, "polyline": "w_owFliubMmJ~Qin@…", "points": 2636},
  "fuel_stops": [
    {
      "sequence": 1,
      "station": {"id": 6237, "opis_id": 72445, "name": "SHEETZ #639", "address": "I-80 Exit 223",
                  "city": "Youngstown", "state": "OH", "latitude": 41.09978, "longitude": -80.64952},
      "mile_marker": 390.1, "offset_miles": 3.7,
      "price_per_gallon": 3.059, "gallons": 35.3, "cost": 107.98,
      "fuel_on_arrival_gallons": 11.0, "fuel_on_departure_gallons": 46.3
    }
    // … 5 more stops
  ],
  "summary": {
    "total_fuel_cost": 705.07, "currency": "USD", "stops": 6,
    "gallons_purchased": 229.4, "gallons_burned": 279.39,
    "start_fuel_gallons": 50.0, "end_fuel_gallons": 0.0, "average_price_per_gallon": 3.074
  },
  "map": {
    "url": "http://localhost:8000/api/v1/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
    "geojson": {"type": "FeatureCollection", "features": ["route LineString", "start", "finish", "6 fuel-stop Points"]}
  },
  "meta": {
    "elapsed_ms": 1420.4, "route_cached": false, "routing_provider": "https://router.project-osrm.org",
    "candidate_stations": 363, "external_api_calls": {"routing": 1, "geocoding": 0, "total": 1}
  }
}
```

The "map" comes in three forms:
- `map.geojson`: paste it into [geojson.io](https://geojson.io) and it renders as-is, with styling hints included.
- `route.polyline`: a Google encoded polyline for mobile and web map SDKs.
- `map.url`: a ready-made Leaflet page. Opening it costs no extra routing call, because the route is already cached.

Errors always use one envelope, `{"error": {"code", "message", "details"}}`:

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Missing or out-of-range parameters |
| 422 | `location_not_found` / `location_outside_usa` | Unknown place, Canadian city, or coordinates outside the USA |
| 422 | `no_route` | No road connection (for example Honolulu → Los Angeles) |
| 422 | `no_feasible_fuel_plan` | The data has a gap longer than the range. `details` gives the mile range of the gap. |
| 429 | `throttled` | More than 120 requests/min from one IP; this protects the free upstream APIs |
| 503 | `upstream_unavailable` / `station_data_not_loaded` | The routing service is down (after failover), or the data hasn't been loaded |

---

## How it works

```
 start, finish ──► geocode ───────────► route ──────────► stations in corridor ──► optimiser ──► JSON + GeoJSON + map
                  (offline gazetteer;   (OSRM, 1 call,    (KD-tree over the        (exact DP,
                   Nominatim only for    simplified to     route, ~5 ms)            ~5 ms)
                   free-form addresses)  ~2.6k points,
                                         cached 24 h)
```

1. **Geocoding needs no API call for normal input.**
   - The fuel file has no coordinates, so `scripts/build_places.py` builds a 745 kB offline gazetteer from [GeoNames](https://www.geonames.org/): 36,915 US and Canadian populated places, normalised spellings, and a handful of curated aliases.
   - The same gazetteer resolves `"City, ST"` input. Only free-form addresses and ZIP codes fall back to Nominatim, and those results are cached.
2. **The route takes one call to OSRM** (the free public server, no key).
   - If it fails, the client tries a second keyless OSRM mirror (FOSSGIS) once, so the worst case is 2 calls.
   - The full 35k-point geometry is simplified to about 2.6k points with Ramer–Douglas–Peucker at 50 m and cached in Redis, keyed by coordinates. Repeated trips cost **0** calls.
3. **Corridor matching** puts every station into an in-memory numpy/KD-tree index, held per worker and rebuilt only when the data import changes.
   - The route is densified to 0.5-mile samples.
   - Each station gets one bounded nearest-neighbour query, which yields its mile marker along the route and its distance from it.
4. **The optimiser** picks the stops and purchase amounts; see the next section.
5. **Money** is computed with `Decimal`: line items are rounded to cents, and the total is the sum of the line items, just like a receipt.

### The optimiser

The purely cheapest plan, the classic "gas station problem", is a linear programme. In practice it produces silly plans. On NYC → LA it makes **15 stops**, several of them 1–2 gallon top-ups that save a few cents each. The API therefore minimises:

```
fuel cost  +  stop_penalty × number_of_stops        (stop_penalty defaults to $10)
```

`core/optimizer.py` solves this exactly with a dynamic programme over (station, fuel level), where fuel is counted in 1-mile units (0.1 gal):
- **Buying:** because the price is linear, the best fill level after a purchase is a running minimum, `after[f'] = min(arr[f'], penalty + f'·c + min_{f<f'}(arr[f] − f·c))`.
- **Driving:** the fuel table shifts by the length of each leg.
- **Cost:** O(stations × tank) with numpy, about 5 ms for 400 candidate stations.

The purchase constraints form an interval (totally unimodular) matrix, so whole-unit purchases lose nothing.

| NYC → LA | stops | fuel cost |
|---|---|---|
| `stop_penalty=0` (pure LP optimum) | 15 | $699.86 |
| **`stop_penalty=10` (default)** | **6** | **$705.07** |

So $5 more buys 9 fewer stops. The test suite checks the optimiser against `scipy.optimize.linprog` on 300 random instances (penalty 0) and against brute force over every stop subset (penalty > 0). It also asserts the physical invariants: the tank never runs dry and is never overfilled.

### Assumptions (all configurable)

- **The truck starts with a full tank.** `start_fuel` changes this. Total cost means *money spent at the pump on this trip*; `gallons_burned` reports total consumption. A trip under 500 miles therefore costs $0 by default.
- **Duplicate station rows:** 597 stations appear several times with different prices. Each station keeps its **lowest** posted price, and `price_samples` records how many rows were seen.
- **Locations are city-level.** All but 8 addresses look like `"I-44, EXIT 283"`, so each station is placed at its town's coordinates (100 % of 6,738 stations matched). Stations within `corridor_miles` of the route count as on-route, and detour distance isn't added.
- **Canadian stations** (620 rows) are kept: some US-to-US routes cross Ontario, and they are simply more expensive.
- **The vehicle** has a 500-mile range and gets 10 mpg (`VEHICLE_RANGE_MILES`, `VEHICLE_MPG`).

---

## Project layout

```
core/              Pure Python + numpy, no Django: geo, polyline codec, RDP/densify, corridor, optimiser, text
apps/places/       Gazetteer model, loader, geocoding (gazetteer → coordinates → Nominatim)
apps/stations/     FuelStation model, CSV loader, versioned in-memory spatial index
apps/routing/      OSRM client (with failover), route cache, planner, DRF views/serializers, Leaflet map
apps/common/       Error envelope, shared HTTP client with per-request call accounting, health, wait_for_db
config/            Settings (12-factor env vars), URLs, WSGI/ASGI
data/              Provided fuel CSV, generated gazetteer (places.csv.gz), curated aliases
scripts/           build_places.py: regenerates the gazetteer from GeoNames dumps
tests/             unit/ (core), integration/ (DB, HTTP, API), live/ (opt-in, real OSRM)
docker/            entrypoint (wait → migrate → load data), gunicorn config
postman/           Collection with a map visualizer
```

## Testing

```bash
uv run pytest                                              # all hermetic tests + coverage (.coveragerc)
uv run pytest tests/unit -q --no-cov                       # just the pure-logic tests
RUN_LIVE_TESTS=1 uv run pytest tests/live -o addopts=""    # one real NYC → LA request
uv run ruff check . && uv run ruff format --check .
```

- The suite can never reach the internet by accident: every test runs with an `httpx.MockTransport` that raises on unregistered hosts. That also lets tests assert exact upstream call counts, such as "a repeated request makes 0 calls".
- The coverage configuration lives in `.coveragerc`: branch coverage, migrations excluded, and `fail_under = 95`.
- CI (`.github/workflows/ci.yml`) runs:
  - ruff, Django checks and the tests on SQLite;
  - the suite again against Postgres in Docker;
  - a boot of the full compose stack with a health check.

## Configuration

Every setting is an environment variable; see `.env.example`. The most relevant:

| Variable | Default |
|---|---|
| `DATABASE_URL` | `sqlite:///db.sqlite3` (compose: Postgres) |
| `REDIS_URL` | unset → in-process cache (compose: Redis) |
| `OSRM_BASE_URLS` | `https://router.project-osrm.org,https://routing.openstreetmap.de/routed-car` |
| `NOMINATIM_BASE_URL`, `GEOCODER_FALLBACK_ENABLED` | public Nominatim, enabled |
| `VEHICLE_RANGE_MILES`, `VEHICLE_MPG` | `500`, `10` |
| `DEFAULT_STOP_PENALTY_USD`, `DEFAULT_CORRIDOR_MILES` | `10`, `5` |
| `ROUTE_CACHE_TTL_SECONDS` | `86400` |
| `API_THROTTLE_RATE` | `120/min` |

## Limitations and next steps

- **Station precision is city-level.** Interstate exit numbers could be matched to OSM `motorway_junction` nodes for exit-level positions, and the detour miles could then be priced into the plan.
- **The public OSRM and Nominatim servers are best-effort demo services.** For production, self-host OSRM (US extract) or use a commercial router; the client takes any OSRM-compatible base URL.
- **Fuel prices are a static snapshot.** A scheduled import with `price_updated_at` would keep them fresh, and the loaders are already idempotent.

## Data and licences

- **Fuel prices:** the provided OPIS file (`data/fuel-prices-for-be-assessment.csv`).
- **Gazetteer:** © [GeoNames](https://www.geonames.org/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Routing:** [OSRM](https://project-osrm.org/) on © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL).
- **Map tiles:** © OpenStreetMap contributors.
- **Geocoding fallback:** [Nominatim](https://nominatim.org/), used within its [usage policy](https://operations.osmfoundation.org/policies/nominatim/): one request per second, identified User-Agent, cached results.
