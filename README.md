# Fuel Route Optimizer API

Django API for the backend assessment. It accepts a start and finish location in the USA, calls OSRM once for the driving route, finds geocoded fuel stations near that route, chooses cost-effective refuel stops for a 500-mile / 10-mpg vehicle, and returns map-ready GeoJSON plus total fuel spend.

## API choices

- Django 6.0.6 is pinned because the official Django download page lists it as the latest stable release.
- Routing uses OSRM's public route API with `geometries=geojson&overview=simplified`, so the API gets route distance and map geometry in one lightweight routing call.
- Route responses are cached by rounded start/finish coordinates. The first request for a route calls OSRM once; repeated requests use the local cache and report `external_api_calls.routing = 0`.
- OSRM uses `overview=simplified` by default to keep the map payload small and fast. Set `OSRM_ROUTE_OVERVIEW=full` only if you need maximum geometry detail.
- Text start/finish geocoding uses Nominatim with local DB caching. Coordinate requests skip geocoding entirely.
- The fuel CSV has no latitude/longitude columns, so station coordinates are a one-time setup step. The included command can use the free U.S. Census batch geocoder, which accepts up to 10,000 records per batch, then fall back to Census Gazetteer city/place centroids for highway-exit rows that are not structured street addresses.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py import_fuel_prices .\data\fuel-prices-for-be-assessment.csv
python manage.py geocode_fuel_stations --provider census
python manage.py geocode_fuel_stations --provider census_places
python manage.py runserver
```

For production or a shared demo, set `GEOCODER_USER_AGENT` to identify the app before using Nominatim.

## Request

`POST http://127.0.0.1:8000/api/routes/optimize/`

```json
{
  "start": "Chicago, IL",
  "finish": "Atlanta, GA",
  "corridor_miles": 25
}
```

Coordinates are also accepted and avoid geocoding calls:

```json
{
  "start": { "lat": 41.8781, "lon": -87.6298 },
  "finish": { "lat": 33.7490, "lon": -84.3880 }
}
```

Optional overrides:

```json
{
  "vehicle_range_miles": 500,
  "mpg": 10,
  "corridor_miles": 25
}
```

## Response shape

The response includes:

- `route`: OSRM distance, duration, and a GeoJSON `LineString`.
- `fuel.total_cost_usd`: total estimated fuel spend.
- `fuel.fuel_stops`: station stops where fuel is purchased.
- `fuel.purchases`: all purchases, including the initial origin-price estimate.
- `map`: a GeoJSON `FeatureCollection` containing the route and fuel-stop points.
- `external_api_calls`: routing and geocoding call counts for that request.

For a fast demo, send the same coordinate request twice. The first response should show `route.cache_hit = false` and `external_api_calls.routing = 1`; the second should show `route.cache_hit = true` and `external_api_calls.routing = 0`.

## Assumptions

- Vehicle max range is 500 miles and efficiency is 10 mpg by default.
- The CSV does not include the price at the user's exact origin. Initial route fuel is priced from the cheapest station found near the start of the route.
- The live request does not geocode fuel stations; it only uses local station coordinates prepared by `geocode_fuel_stations`.
- A route is considered fuel-feasible only when each planned leg is within the vehicle range.

## Tests

```powershell
python manage.py test
```

## Loom demo checklist

Keep it under 5 minutes:

1. Show `requirements.txt`, `routes/services.py`, and the management commands.
2. Run or mention setup: migrate, import CSV, geocode stations.
3. In Postman, send a coordinate request and point out `external_api_calls.routing = 1`.
4. Show `fuel.total_cost_usd`, `fuel.fuel_stops`, and the `map` GeoJSON.
5. Mention that repeated text geocodes come from `GeocodeCache` and repeated routes come from `RouteCache`.

## GitHub handoff

```powershell
git init
git add .
git commit -m "Build fuel route optimizer API"
git branch -M main
git remote add origin <repo-url>
git push -u origin main
```
