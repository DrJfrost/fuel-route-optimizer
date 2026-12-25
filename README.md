# Fuel Route Optimizer

A Django API that takes a start and finish location in the USA and returns:
- the driving route on a map,
- the cheapest places to refuel along it (500-mile range, 10 mpg, prices from the provided OPIS truck-stop file),
- the total fuel cost.

![New York to Los Angeles: 6 fuel stops, $712.62](docs/map-new-york-los-angeles.png)

| | |
|---|---|
| **Routing API calls per request** | **1** for a new route, **0** when repeated (cached). Typed addresses add one geocoding call each. |
| **Latency** | ~0.2–1.4 s on a cold route (almost all of it is the routing API); **~10–20 ms** warm |
| **Fuel optimisation** | Dynamic programme, exact on its 1-mile grid; verified against an LP solver and brute force |
| **Stack** | Python 3.15 · Django 6.1 · DRF 3.18 · PostgreSQL 19 · Redis 8 · uv · Docker Compose |
| **Tests** | 243 tests (pytest + hypothesis), ~5 s, 99.6 % branch coverage (gate: 95 %) |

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
| `start_fuel` | `1.0` | Fuel in the tank at departure, as a fraction of a full tank (minimum `0.05`, i.e. 25 miles, to reach a first station) |
| `stop_penalty` | `10` | Dollars a stop must save to be worth making. `0` = absolutely cheapest bill (see [below](#the-optimiser)) |
| `corridor_miles` | `5` | Maximum distance from the route for a station to be considered |
| `reserve_miles` | `0` | Safety reserve: the plan never lets the tank drop below this many miles of range |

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
      "station": {"id": 6487, "opis_id": 72782, "name": "SHEETZ #791", "address": "I-76, Exit 57",
                  "city": "North Jackson", "state": "OH", "latitude": 41.10006, "longitude": -80.85731},
      "mile_marker": 399.4, "offset_miles": 1.3,
      "price_per_gallon": 3.06566666, "gallons": 35.83, "cost": 109.84,
      "fuel_on_arrival_gallons": 9.933, "fuel_on_departure_gallons": 45.764
    }
    // … 5 more stops
  ],
  "summary": {
    "total_fuel_cost": 712.62, "currency": "USD", "stops": 6,
    "gallons_purchased": 230.851, "gallons_burned": 280.839,
    "start_fuel_gallons": 50.0, "end_fuel_gallons": 0.012, "average_price_per_gallon": 3.087,
    "fuel_burned_value": 866.93,
    "note": "total_fuel_cost is the money spent at the 6 fuel stop(s) on this trip. The vehicle also starts with 50 gal; fuel_burned_value prices all 280.8 gal burned, starting tank included."
  },
  "map": {
    "url": "http://localhost:8000/api/v1/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
    "geojson": {"type": "FeatureCollection", "features": ["route LineString", "start", "finish", "6 fuel-stop Points"]}
  },
  "meta": {
    "elapsed_ms": 1335.1, "route_cached": false, "routing_provider": "https://router.project-osrm.org",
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
| 422 | `location_not_found` / `location_outside_usa` | Unknown place, a Canadian city, or coordinates outside the USA (Mexico, Canada, open sea) |
| 422 | `no_route` | No road connection (for example Honolulu → Los Angeles) |
| 422 | `no_feasible_fuel_plan` | The data has a gap longer than the range. `details` gives the mile range of the gap. |
| 429 | `throttled` | More than 120 requests/min from one IP (API and map page); this protects the free upstream APIs |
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

The purely cheapest plan, the classic "gas station problem", is a linear programme. In practice it produces silly plans, with strings of 1–2 gallon top-ups that each save a few cents. The API therefore minimises:

```
fuel cost  +  stop_penalty × number_of_stops        (stop_penalty defaults to $10)
```

`core/optimizer.py` solves this exactly with a dynamic programme over (station, fuel level), where fuel is counted in 1-mile units (0.1 gal):
- **Buying:** because the price is linear, the best fill level after a purchase is a running minimum, `after[f'] = min(arr[f'], penalty + f'·c + min_{f<f'}(arr[f] − f·c))`.
- **Driving:** the fuel table shifts by the length of each leg.
- **Detours:** a station `d` miles off the route is only usable if you arrive with `d` miles of fuel, and the `2d` round trip is bought and paid for like any other fuel.
- **Safety:** distances are rounded *up* and the starting fuel *down*. The chosen stops are then replayed with real distances, so the plan can never run dry or overfill the tank because of rounding.
- **Cost:** O(stations × tank) with numpy, about 5 ms for 400 candidate stations.

On grid-aligned inputs (whole-mile positions and detours) the purchase constraints form an interval, totally unimodular, matrix, so whole-unit purchases lose nothing and the plan is exactly optimal. Real inputs are rounded conservatively to that 1-mile grid. Against a 0.1-mile grid, NYC → LA differs by 3 cents ($712.62 vs $712.59).

| NYC → LA | stops | fuel cost |
|---|---|---|
| `stop_penalty=0` (pure optimum) | 8 | $708.00 |
| **`stop_penalty=10` (default)** | **6** | **$712.62** |

So $4.62 more buys 2 fewer stops. Before detours were priced in, the pure optimum made 15 stops, because tiny off-route top-ups looked free. The test suite checks the optimiser three ways, all on whole-mile inputs:
- against `scipy.optimize.linprog` on 300 random instances (penalty 0);
- against brute force over every stop subset (penalty > 0);
- against brute force with detours, an LP per subset that charges each stop's round trip.

On random fractional inputs it also asserts the physical invariants: the tank never runs dry and is never overfilled.

### Assumptions (all configurable)

- **The truck starts with a full tank.** `start_fuel` changes this. `total_fuel_cost` is the *money spent at the pump on this trip*, so a trip under 500 miles costs $0. Because that can surprise a reader, every response also includes:
  - `fuel_burned_value`: all fuel burned, starting tank included, priced at the average paid, or at the median corridor price when there is no stop;
  - `note`: a one-line explanation of the totals.
- **No safety reserve by default:** plans may reach a station nearly empty. `reserve_miles` keeps a margin, and the detour charge is a straight line from the route to the town centre.
- **Duplicate station rows:** 597 stations appear several times with different prices. Each station keeps its **lowest** posted price, and `price_samples` records how many rows were seen.
- **Locations are city-level.** All but 8 addresses look like `"I-44, EXIT 283"`, so each station is placed at its town's coordinates (100 % of 6,738 stations matched). Stations within `corridor_miles` of the route are candidates, and the distance to the town is charged as a round-trip detour. That is conservative, because most truck stops sit right at the interstate exit.
- **Fuel stops are US-only.** Canadian stations (620 rows) are loaded but not offered, since a cheap Windsor, ON stop on a Detroit trip would mean a border crossing. `ALLOW_CANADIAN_STATIONS=1` enables them.
- **"Inside the USA" for coordinates** means:
  - inside the US bounding boxes and north of the US–Mexico border line;
  - a US town within about 60 miles, which rejects the open sea and the Bahamas;
  - the nearest town not Canadian.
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
| `API_THROTTLE_RATE`, `NUM_PROXIES` | `120/min`, `0`. Set `NUM_PROXIES` to the number of trusted reverse proxies, otherwise `X-Forwarded-For` is ignored. |
| `ALLOW_CANADIAN_STATIONS` | `0` |
| `DJANGO_HTTPS` | `0`. Set to `1` behind HTTPS to turn on redirects, secure cookies and HSTS. |

## Limitations and next steps

- **Station precision is city-level.** Interstate exit numbers could be matched to OSM `motorway_junction` nodes for exit-level positions, which would make the detour charge exact.
- **Remote Alaska coordinates** far from any gazetteer town are rejected as "outside the USA". A proper US boundary polygon would fix that.
- **The public OSRM and Nominatim servers are best-effort demo services.** For production, self-host OSRM (US extract) or use a commercial router; the client takes any OSRM-compatible base URL.
- **Fuel prices are a static snapshot.** A scheduled import with `price_updated_at` would keep them fresh, and the loaders are already idempotent.

## Data and licences

- **Fuel prices:** the provided OPIS file (`data/fuel-prices-for-be-assessment.csv`).
- **Gazetteer:** © [GeoNames](https://www.geonames.org/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Routing:** [OSRM](https://project-osrm.org/) on © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL).
- **Map tiles:** © OpenStreetMap contributors.
- **Geocoding fallback:** [Nominatim](https://nominatim.org/), following its [usage policy](https://operations.osmfoundation.org/policies/nominatim/): identified User-Agent, cached results, and at most one request per second *per worker process*. With several workers, a shared Redis-based limiter would be needed.
