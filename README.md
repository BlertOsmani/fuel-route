# Fuel Route API

A Django REST API that returns a US driving route, cost-optimal fuel purchases along that fixed route, a renderable GeoJSON map, and total fuel cost for a vehicle with a 500-mile range and 10 mpg efficiency.

## Cost boundary

This project does not require a paid service:

- Django, PostgreSQL, and all Python packages are open source.
- Geoapify's Free plan requires no credit card and does not automatically charge for overage.
- Station geocoding is capped at 5,000 addresses per command run, below the free daily allowance when using half-credit asynchronous batches.

Create one free API key at [Geoapify](https://myprojects.geoapify.com/). Attribution is preserved in every response.

## Architecture

The endpoint makes two cached forward-geocoding calls and one cached route call on a cold request. One `fuel_routes` Django app owns the models, manager, serializer, ViewSet, services, import command, and provider integration. A single `ModelSerializer` validates `start` and `finish` and represents the persisted route plan; the service owns calculation and persistence. A `ModelViewSet` and `SimpleRouter` provide the standard create, list, and retrieve actions.

## Setup

Requirements: Python 3.13 or newer, PostgreSQL 15 or newer, and a Geoapify Free-plan key.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env
# Replace the placeholders in .env, then initialize PostgreSQL.
createdb fuel_route
python manage.py migrate
python manage.py createcachetable
```

Start the app with `python manage.py runserver`. The API is at `http://localhost:8000`; interactive OpenAPI documentation is at `http://localhost:8000/api/docs/`.

### Load the supplied prices

The CSV is committed at `data/fuel-prices.csv`. Importing rows is local and idempotent:

```bash
python manage.py import_fuel_stations data/fuel-prices.csv --skip-geocoding
```

Stations need coordinates before live routes can select them. Submit at most 5,000 free batch lookups on day one, then collect completed results:

```bash
python manage.py import_fuel_stations data/fuel-prices.csv --max-addresses 5000
python manage.py import_fuel_stations data/fuel-prices.csv --resume --wait
```

After the free quota resets, repeat those two commands for the remaining addresses. Job IDs are stored before polling, so interruption does not resubmit charged work. Uncertain city-level results are rejected rather than placed inaccurately on a route.

## API

`POST /api/v1/routes/fuel-plan`

```bash
curl --request POST http://localhost:8000/api/v1/routes/fuel-plan \
  --header 'Content-Type: application/json' \
  --data '{"start":"Chicago, IL","finish":"Denver, CO"}'
```

Successful creation returns HTTP 201 with an integer ID and creation timestamp, the two submitted queries, resolved endpoints, route distance/duration, gallons consumed and purchased, ordered stops, total cost, and a GeoJSON FeatureCollection. List historical results with `GET /api/v1/routes/fuel-plan`, or retrieve one with `GET /api/v1/routes/fuel-plan/{id}`.

The vehicle starts with a full 50-gallon tank because the assignment provides neither an initial fuel level nor an origin fuel price. Therefore `total_cost_usd` covers purchases after departure; `consumed_gallons` and `purchased_gallons` make this explicit.

## Configuration

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required Django signing secret. |
| `DJANGO_DEBUG` | `true` only for local development. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts. |
| `POSTGRES_DB` | Required PostgreSQL database name. |
| `POSTGRES_USER` | Required PostgreSQL role. |
| `POSTGRES_PASSWORD` | Required PostgreSQL password. |
| `POSTGRES_HOST` | Required PostgreSQL host. |
| `POSTGRES_PORT` | Required PostgreSQL port. |
| `GEOAPIFY_API_KEY` | Free-plan provider key. |
| `PROVIDER_CONNECT_TIMEOUT_SECONDS` | Provider connection timeout. |
| `PROVIDER_READ_TIMEOUT_SECONDS` | Provider response timeout. |

## Tests and quality checks

```bash
pytest
ruff check .
ruff format --check .
pydocstyle fuel_routes config
```

Tests stub external HTTP and never spend provider credits. They cover optimizer edge cases, API response/error bodies, caching and call counts, CSV anomalies, and import idempotency logic.

## Provider-call budget

| Cache state | Calls |
|---|---:|
| Cold start and finish | 3 |
| One geocode cached | 2 |
| Both geocodes cached | 1 |
| Route cached | 0 |

DRF returns its standard field-keyed validation errors and `{"detail":"..."}` responses for expected service failures.

