from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
import math
from typing import Any, Optional
from urllib import error, parse, request

from django.conf import settings

from .models import FuelStation, GeocodeCache, RouteCache


MILES_PER_METER = 0.000621371
MILES_PER_LAT_DEGREE = 69.0
EPSILON_MILES = 0.05


class RouteOptimizationError(Exception):
    def __init__(self, message: str, status_code: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class Coordinate:
    latitude: float
    longitude: float

    def as_osrm_pair(self) -> str:
        return f"{self.longitude:.6f},{self.latitude:.6f}"


@dataclass(frozen=True)
class LocationResult:
    coordinate: Coordinate
    label: str
    provider: str
    external_calls: int = 0


@dataclass(frozen=True)
class CandidateStation:
    station_id: int
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    retail_price: float
    latitude: float
    longitude: float
    route_mile: float
    detour_miles: float


@dataclass(frozen=True)
class FuelSource:
    kind: str
    route_mile: float
    price: float
    station: Optional[CandidateStation] = None


def build_optimized_route(payload: dict[str, Any]) -> dict[str, Any]:
    corridor_miles = _positive_float(
        payload.get("corridor_miles", settings.ROUTE_CORRIDOR_MILES),
        "corridor_miles",
    )
    vehicle_range_miles = _positive_float(
        payload.get("vehicle_range_miles", settings.VEHICLE_RANGE_MILES),
        "vehicle_range_miles",
    )
    mpg = _positive_float(payload.get("mpg", settings.VEHICLE_MPG), "mpg")

    start = resolve_location(payload, "start")
    finish = resolve_location(payload, "finish")
    _validate_usa_coordinate(start.coordinate, "start")
    _validate_usa_coordinate(finish.coordinate, "finish")

    route = fetch_osrm_route(start.coordinate, finish.coordinate)
    candidates = find_candidate_stations(
        route["geometry"]["coordinates"],
        route["distance_miles"],
        corridor_miles,
    )
    plan = plan_fuel_purchases(
        candidates=candidates,
        total_route_miles=route["distance_miles"],
        vehicle_range_miles=vehicle_range_miles,
        mpg=mpg,
        origin_price_window_miles=float(settings.ORIGIN_PRICE_WINDOW_MILES),
    )

    route_feature = {
        "type": "Feature",
        "properties": {
            "kind": "route",
            "distance_miles": round(route["distance_miles"], 2),
            "duration_minutes": round(route["duration_seconds"] / 60, 1),
            "provider": route["provider"],
            "cache_hit": route.get("cache_hit", False),
        },
        "geometry": route["geometry"],
    }
    stop_features = [
        {
            "type": "Feature",
            "properties": {
                "kind": "fuel_stop",
                "station_id": stop["station_id"],
                "name": stop["name"],
                "price_per_gallon": stop["price_per_gallon"],
                "purchase_gallons": stop["purchase_gallons"],
                "purchase_cost_usd": stop["purchase_cost_usd"],
                "route_mile": stop["route_mile"],
                "detour_miles": stop["detour_miles"],
            },
            "geometry": {
                "type": "Point",
                "coordinates": [stop["longitude"], stop["latitude"]],
            },
        }
        for stop in plan["fuel_stops"]
    ]

    return {
        "start": _location_response(start),
        "finish": _location_response(finish),
        "route": route,
        "fuel": {
            "vehicle_range_miles": vehicle_range_miles,
            "mpg": mpg,
            "tank_capacity_gallons": round(vehicle_range_miles / mpg, 2),
            "candidate_station_count": len(candidates),
            "total_gallons": plan["total_gallons"],
            "total_cost_usd": plan["total_cost_usd"],
            "initial_price_reference": plan["initial_price_reference"],
            "fuel_stops": plan["fuel_stops"],
            "purchases": plan["purchases"],
        },
        "map": {
            "type": "FeatureCollection",
            "features": [route_feature, *stop_features],
        },
        "external_api_calls": {
            "routing": route.get("external_calls", 1),
            "geocoding": start.external_calls + finish.external_calls,
        },
        "attribution": {
            "routing": "Route geometry and distance from OSRM using OpenStreetMap data.",
            "geocoding": "Text location geocoding from Nominatim/OpenStreetMap when coordinates are not supplied.",
            "fuel_prices": "Fuel prices imported from data/fuel-prices-for-be-assessment.csv.",
        },
        "assumptions": [
            "Fuel station coordinates are read from the local database; run geocode_fuel_stations after importing the CSV.",
            "Route and text-geocode responses are cached locally to avoid repeated external API calls.",
            "Because the fuel CSV does not include an origin fuel price, initial route fuel is priced from the cheapest in-route station near the origin.",
        ],
    }


def resolve_location(payload: dict[str, Any], field: str) -> LocationResult:
    value = payload.get(field)
    lat = payload.get(f"{field}_lat")
    lon = payload.get(f"{field}_lon", payload.get(f"{field}_lng"))

    if isinstance(value, dict):
        lat = value.get("lat", value.get("latitude", lat))
        lon = value.get("lon", value.get("lng", value.get("longitude", lon)))
        label = value.get("label") or field
    else:
        label = str(value).strip() if value is not None else field

    if lat is not None or lon is not None:
        if lat is None or lon is None:
            raise RouteOptimizationError(f"Both latitude and longitude are required for {field}.")
        coordinate = Coordinate(_bounded_float(lat, "latitude", -90, 90), _bounded_float(lon, "longitude", -180, 180))
        return LocationResult(coordinate=coordinate, label=label, provider="request")

    if not isinstance(value, str) or not value.strip():
        raise RouteOptimizationError(
            f"Provide {field} as a string location or as lat/lon coordinates."
        )

    return geocode_location(value.strip())


def geocode_location(query: str) -> LocationResult:
    cache_key = " ".join(query.lower().split())
    cached = GeocodeCache.objects.filter(query=cache_key).first()
    if cached:
        return LocationResult(
            coordinate=Coordinate(cached.latitude, cached.longitude),
            label=cached.display_name or query,
            provider=f"{cached.provider}:cache",
        )

    params = parse.urlencode(
        {
            "format": "jsonv2",
            "q": query,
            "countrycodes": "us",
            "limit": "1",
            "addressdetails": "1",
        }
    )
    url = f"{settings.NOMINATIM_BASE_URL.rstrip('/')}/search?{params}"
    data = _fetch_json(url, headers={"User-Agent": settings.GEOCODER_USER_AGENT})
    if not data:
        raise RouteOptimizationError(f"Could not geocode location: {query}", 422, "geocode_failed")

    match = data[0]
    coordinate = Coordinate(float(match["lat"]), float(match["lon"]))
    display_name = match.get("display_name", query)
    GeocodeCache.objects.create(
        query=cache_key,
        latitude=coordinate.latitude,
        longitude=coordinate.longitude,
        display_name=display_name[:500],
        provider="nominatim",
    )
    return LocationResult(
        coordinate=coordinate,
        label=display_name,
        provider="nominatim",
        external_calls=1,
    )


def fetch_osrm_route(start: Coordinate, finish: Coordinate) -> dict[str, Any]:
    cache_key = _route_cache_key(start, finish)
    cached = RouteCache.objects.filter(cache_key=cache_key).first()
    if cached:
        return {
            "distance_miles": cached.distance_miles,
            "duration_seconds": cached.duration_seconds,
            "geometry": cached.geometry,
            "provider": f"{cached.provider}:cache",
            "cache_hit": True,
            "external_calls": 0,
        }

    coordinates = f"{start.as_osrm_pair()};{finish.as_osrm_pair()}"
    params = parse.urlencode(
        {
            "overview": settings.OSRM_ROUTE_OVERVIEW,
            "geometries": "geojson",
            "steps": "false",
            "annotations": "false",
        }
    )
    url = f"{settings.OSRM_BASE_URL.rstrip('/')}/route/v1/driving/{coordinates}?{params}"
    data = _fetch_json(url)
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RouteOptimizationError(
            f"OSRM could not find a route between the supplied locations: {data.get('message', data.get('code'))}",
            422,
            "route_failed",
        )

    route = data["routes"][0]
    result = {
        "distance_miles": route["distance"] * MILES_PER_METER,
        "duration_seconds": route["duration"],
        "geometry": route["geometry"],
        "provider": "OSRM",
        "cache_hit": False,
        "external_calls": 1,
    }
    RouteCache.objects.update_or_create(
        cache_key=cache_key,
        defaults={
            "start_latitude": start.latitude,
            "start_longitude": start.longitude,
            "finish_latitude": finish.latitude,
            "finish_longitude": finish.longitude,
            "distance_miles": result["distance_miles"],
            "duration_seconds": result["duration_seconds"],
            "geometry": result["geometry"],
            "provider": "OSRM",
        },
    )
    return result


def find_candidate_stations(
    route_coordinates: list[list[float]],
    total_route_miles: float,
    corridor_miles: float,
) -> list[CandidateStation]:
    if len(route_coordinates) < 2:
        raise RouteOptimizationError("The route geometry is too short to optimize.")

    station_count = FuelStation.objects.filter(
        latitude__isnull=False,
        longitude__isnull=False,
    ).count()
    if station_count == 0:
        raise RouteOptimizationError(
            "No geocoded fuel stations found. Run `python manage.py geocode_fuel_stations` after importing the fuel CSV.",
            409,
            "stations_not_geocoded",
        )

    lons = [point[0] for point in route_coordinates]
    lats = [point[1] for point in route_coordinates]
    lat0 = sum(lats) / len(lats)
    cos_lat = max(0.15, math.cos(math.radians(lat0)))
    lat_margin = corridor_miles / MILES_PER_LAT_DEGREE + 0.1
    lon_margin = corridor_miles / (MILES_PER_LAT_DEGREE * cos_lat) + 0.1

    match_coordinates = _thin_route_coordinates(
        route_coordinates,
        max_points=int(settings.ROUTE_MATCH_MAX_POINTS),
    )
    route_points = [_project(lon, lat, lat0) for lon, lat in match_coordinates]
    segment_lengths = [
        math.hypot(route_points[i + 1][0] - route_points[i][0], route_points[i + 1][1] - route_points[i][1])
        for i in range(len(route_points) - 1)
    ]
    cumulative = [0.0]
    for length in segment_lengths:
        cumulative.append(cumulative[-1] + length)
    projected_total = cumulative[-1]
    if projected_total <= 0:
        raise RouteOptimizationError("The route geometry has zero length.")
    mile_scale = total_route_miles / projected_total

    stations = FuelStation.objects.filter(
        latitude__gte=min(lats) - lat_margin,
        latitude__lte=max(lats) + lat_margin,
        longitude__gte=min(lons) - lon_margin,
        longitude__lte=max(lons) + lon_margin,
    ).exclude(latitude__isnull=True).exclude(longitude__isnull=True)

    candidates: list[CandidateStation] = []
    for station in stations.only(
        "id",
        "opis_id",
        "name",
        "address",
        "city",
        "state",
        "retail_price",
        "latitude",
        "longitude",
    ):
        point = _project(station.longitude, station.latitude, lat0)
        detour, projected_mile = _nearest_route_measure(point, route_points, segment_lengths, cumulative)
        if detour <= corridor_miles:
            candidates.append(
                CandidateStation(
                    station_id=station.id,
                    opis_id=station.opis_id,
                    name=station.name,
                    address=station.address,
                    city=station.city,
                    state=station.state,
                    retail_price=float(station.retail_price),
                    latitude=station.latitude,
                    longitude=station.longitude,
                    route_mile=max(0.0, min(total_route_miles, projected_mile * mile_scale)),
                    detour_miles=detour,
                )
            )

    candidates.sort(key=lambda item: (item.route_mile, item.retail_price))
    return _dedupe_candidates(candidates)


def plan_fuel_purchases(
    candidates: list[CandidateStation],
    total_route_miles: float,
    vehicle_range_miles: float,
    mpg: float,
    origin_price_window_miles: float,
) -> dict[str, Any]:
    if total_route_miles <= 0:
        raise RouteOptimizationError("Route distance must be greater than zero.")

    origin_source = _origin_fuel_source(
        candidates,
        total_route_miles,
        vehicle_range_miles,
        origin_price_window_miles,
    )
    stations = [
        candidate
        for candidate in candidates
        if EPSILON_MILES < candidate.route_mile < total_route_miles - EPSILON_MILES
    ]
    stations.sort(key=lambda item: item.route_mile)

    purchases: list[dict[str, Any]] = []
    current_source = origin_source
    current_position = 0.0
    fuel_miles_available = 0.0

    guard = 0
    while current_position < total_route_miles - EPSILON_MILES:
        guard += 1
        if guard > len(stations) + 5:
            raise RouteOptimizationError("Fuel planning did not converge.", 500, "planning_failed")

        distance_to_destination = total_route_miles - current_position
        reachable = [
            station
            for station in stations
            if station.route_mile > current_position + EPSILON_MILES
            and station.route_mile - current_position <= vehicle_range_miles + EPSILON_MILES
        ]

        if distance_to_destination <= vehicle_range_miles + EPSILON_MILES:
            cheaper = _first_cheaper_station(reachable, current_source.price)
            if cheaper:
                target_mile = cheaper.route_mile
                target_station = cheaper
                desired_fuel_miles = target_mile - current_position
            else:
                target_mile = total_route_miles
                target_station = None
                desired_fuel_miles = distance_to_destination
        else:
            cheaper = _first_cheaper_station(reachable, current_source.price)
            if cheaper:
                target_mile = cheaper.route_mile
                target_station = cheaper
                desired_fuel_miles = target_mile - current_position
            else:
                if not reachable:
                    raise RouteOptimizationError(
                        f"No fuel station found within {vehicle_range_miles:g} miles after mile {current_position:.1f}.",
                        422,
                        "route_not_fuel_feasible",
                    )
                target_station = min(reachable, key=lambda item: (item.retail_price, -item.route_mile))
                target_mile = target_station.route_mile
                desired_fuel_miles = vehicle_range_miles

        gallons_to_buy = max(0.0, desired_fuel_miles - fuel_miles_available) / mpg
        if gallons_to_buy > 0.001:
            purchases.append(_purchase_to_dict(current_source, gallons_to_buy))
            fuel_miles_available += gallons_to_buy * mpg

        travel_miles = target_mile - current_position
        if travel_miles <= 0:
            raise RouteOptimizationError("Fuel planner selected a non-forward stop.", 500, "planning_failed")
        fuel_miles_available = max(0.0, fuel_miles_available - travel_miles)
        current_position = target_mile

        if target_station is None:
            break
        current_source = FuelSource(
            kind="station",
            route_mile=target_station.route_mile,
            price=target_station.retail_price,
            station=target_station,
        )

    total_gallons = sum(item["purchase_gallons"] for item in purchases)
    total_cost = sum(item["purchase_cost_usd"] for item in purchases)
    fuel_stops = [
        item
        for item in purchases
        if item["source_type"] == "station"
    ]

    return {
        "total_gallons": round(total_gallons, 2),
        "total_cost_usd": round(total_cost, 2),
        "initial_price_reference": _station_reference(origin_source.station),
        "fuel_stops": fuel_stops,
        "purchases": purchases,
    }


def _fetch_json(url: str, headers: Optional[dict[str, str]] = None, timeout: float = 12.0) -> Any:
    req = request.Request(url, headers=headers or {})
    try:
        with request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except error.HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")[:300]
        raise RouteOptimizationError(
            f"External API returned HTTP {exc.code}: {message}",
            502,
            "external_api_error",
        ) from exc
    except (error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RouteOptimizationError(
            f"External API request failed: {exc}",
            502,
            "external_api_error",
        ) from exc


def _positive_float(value: Any, field: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise RouteOptimizationError(f"{field} must be a positive number.") from exc
    if parsed <= 0:
        raise RouteOptimizationError(f"{field} must be a positive number.")
    return parsed


def _bounded_float(value: Any, field: str, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise RouteOptimizationError(f"{field} must be numeric.") from exc
    if parsed < minimum or parsed > maximum:
        raise RouteOptimizationError(f"{field} must be between {minimum} and {maximum}.")
    return parsed


def _validate_usa_coordinate(coordinate: Coordinate, label: str) -> None:
    if not (18.0 <= coordinate.latitude <= 72.0 and -170.0 <= coordinate.longitude <= -65.0):
        raise RouteOptimizationError(f"{label} must be within the USA.")


def _location_response(location: LocationResult) -> dict[str, Any]:
    return {
        "label": location.label,
        "latitude": location.coordinate.latitude,
        "longitude": location.coordinate.longitude,
        "provider": location.provider,
    }


def _route_cache_key(start: Coordinate, finish: Coordinate) -> str:
    return (
        f"driving:"
        f"{start.latitude:.5f},{start.longitude:.5f}:"
        f"{finish.latitude:.5f},{finish.longitude:.5f}:"
        f"{settings.OSRM_ROUTE_OVERVIEW}"
    )


def _thin_route_coordinates(
    coordinates: list[list[float]],
    max_points: int,
) -> list[list[float]]:
    if max_points <= 0 or len(coordinates) <= max_points:
        return coordinates
    if max_points == 1:
        return [coordinates[0]]

    step = (len(coordinates) - 1) / (max_points - 1)
    thinned = [coordinates[round(index * step)] for index in range(max_points)]
    thinned[0] = coordinates[0]
    thinned[-1] = coordinates[-1]
    return thinned


def _project(longitude: float, latitude: float, reference_latitude: float) -> tuple[float, float]:
    x = longitude * MILES_PER_LAT_DEGREE * math.cos(math.radians(reference_latitude))
    y = latitude * MILES_PER_LAT_DEGREE
    return x, y


def _nearest_route_measure(
    point: tuple[float, float],
    route_points: list[tuple[float, float]],
    segment_lengths: list[float],
    cumulative: list[float],
) -> tuple[float, float]:
    best_distance = math.inf
    best_mile = 0.0
    px, py = point
    for index, length in enumerate(segment_lengths):
        if length <= 0:
            continue
        ax, ay = route_points[index]
        bx, by = route_points[index + 1]
        dx = bx - ax
        dy = by - ay
        t = ((px - ax) * dx + (py - ay) * dy) / (length * length)
        t = max(0.0, min(1.0, t))
        nearest_x = ax + t * dx
        nearest_y = ay + t * dy
        distance = math.hypot(px - nearest_x, py - nearest_y)
        if distance < best_distance:
            best_distance = distance
            best_mile = cumulative[index] + length * t
    return best_distance, best_mile


def _dedupe_candidates(candidates: list[CandidateStation]) -> list[CandidateStation]:
    best_by_station: dict[int, CandidateStation] = {}
    for candidate in candidates:
        existing = best_by_station.get(candidate.station_id)
        if existing is None or candidate.detour_miles < existing.detour_miles:
            best_by_station[candidate.station_id] = candidate
    return sorted(best_by_station.values(), key=lambda item: (item.route_mile, item.retail_price))


def _origin_fuel_source(
    candidates: list[CandidateStation],
    total_route_miles: float,
    vehicle_range_miles: float,
    origin_price_window_miles: float,
) -> FuelSource:
    if not candidates:
        raise RouteOptimizationError(
            "No geocoded fuel stations were found near the route corridor.",
            422,
            "no_route_stations",
        )

    preferred_window = min(origin_price_window_miles, vehicle_range_miles, total_route_miles)
    reference_pool = [
        station for station in candidates if station.route_mile <= preferred_window + EPSILON_MILES
    ]
    if not reference_pool:
        reference_pool = [
            station for station in candidates if station.route_mile <= min(vehicle_range_miles, total_route_miles) + EPSILON_MILES
        ]
    if not reference_pool:
        raise RouteOptimizationError(
            "No fuel station found close enough to the start to estimate origin fuel price.",
            422,
            "no_origin_price",
        )

    station = min(reference_pool, key=lambda item: item.retail_price)
    return FuelSource(
        kind="origin_estimate",
        route_mile=0.0,
        price=station.retail_price,
        station=station,
    )


def _first_cheaper_station(
    reachable: list[CandidateStation],
    current_price: float,
) -> Optional[CandidateStation]:
    for station in reachable:
        if station.retail_price < current_price - 0.0001:
            return station
    return None


def _purchase_to_dict(source: FuelSource, gallons: float) -> dict[str, Any]:
    cost = gallons * source.price
    station = source.station
    base = {
        "source_type": source.kind,
        "route_mile": round(source.route_mile, 2),
        "price_per_gallon": round(source.price, 4),
        "purchase_gallons": round(gallons, 2),
        "purchase_cost_usd": round(cost, 2),
    }
    if station is None:
        return base
    return {
        **base,
        **_station_reference(station),
    }


def _station_reference(station: Optional[CandidateStation]) -> Optional[dict[str, Any]]:
    if station is None:
        return None
    return {
        "station_id": station.station_id,
        "opis_id": station.opis_id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "retail_price": round(station.retail_price, 4),
        "latitude": station.latitude,
        "longitude": station.longitude,
        "route_mile": round(station.route_mile, 2),
        "detour_miles": round(station.detour_miles, 2),
    }


def decimal_from_price(value: str) -> Decimal:
    return Decimal(value).quantize(Decimal("0.00001"))
