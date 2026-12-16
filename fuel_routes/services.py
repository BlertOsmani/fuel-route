"""Route projection, fuel optimization, and route-planning services."""

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from typing import Any, Protocol

from fuel_routes.exceptions import FuelPlanInfeasible, LocationOutsideUSA, ProviderError
from fuel_routes.managers import FuelStationManager
from fuel_routes.models import FuelStation, RoutePlan

EFFICIENCY_MPG = Decimal("10")
TANK_CAPACITY_GALLONS = Decimal("50")
MAX_RANGE_MILES = EFFICIENCY_MPG * TANK_CAPACITY_GALLONS
METERS_PER_MILE = Decimal("1609.344")
MONEY_QUANTUM = Decimal("0.01")
EARTH_RADIUS_MILES = 3958.7613
LATITUDE_MILES_PER_DEGREE = 69.0
LONGITUDE_MILES_PER_DEGREE = 69.172
CORRIDOR_MILES = 3.0


@dataclass(frozen=True)
class ResolvedLocation:
    """Represent a provider-resolved location."""

    query: str
    formatted: str
    latitude: float
    longitude: float
    country_code: str


@dataclass(frozen=True)
class RouteData:
    """Represent the provider's normalized route result."""

    geometry: dict[str, Any]
    distance_meters: float
    duration_seconds: float
    attribution: str


class RoutingProvider(Protocol):
    """Define the provider operations required by route planning."""

    def geocode(self, query: str) -> ResolvedLocation:
        """Resolve a user-supplied location."""
        ...

    def route(self, start: ResolvedLocation, finish: ResolvedLocation) -> RouteData:
        """Return a driving route between resolved locations."""
        ...


@dataclass(frozen=True)
class StationOnRoute:
    """Associate a persisted station with its projection onto a route."""

    station: FuelStation
    route_mile: Decimal
    distance_from_route_miles: Decimal


@dataclass(frozen=True)
class FuelStop:
    """Represent a selected station and its purchase."""

    station: StationOnRoute
    gallons_purchased: Decimal
    purchase_cost: Decimal


@dataclass(frozen=True)
class FuelPlan:
    """Represent the optimized purchases for one fixed route."""

    stops: tuple[FuelStop, ...]
    consumed_gallons: Decimal
    purchased_gallons: Decimal
    total_cost: Decimal


@dataclass(frozen=True)
class RoutePlanResult:
    """Represent the complete route-planning result."""

    start: ResolvedLocation
    finish: ResolvedLocation
    route: RouteData
    fuel_plan: FuelPlan


class CreateRoutePlan:
    """Calculate and persist route plans."""

    def __init__(self, provider: RoutingProvider, stations: FuelStationManager) -> None:
        """Initialize the use case with its provider and station manager."""
        self._provider = provider
        self._stations = stations

    def create(self, start: str, finish: str) -> RoutePlan:
        """Create a persisted cost-optimal fuel plan between two US locations."""
        resolved_start = self._provider.geocode(start)
        resolved_finish = self._provider.geocode(finish)
        self._validate_us(resolved_start)
        self._validate_us(resolved_finish)
        route = self._provider.route(resolved_start, resolved_finish)
        candidates = find_stations_along_route(
            self._stations.geocoded(),
            _route_coordinates(route.geometry),
        )
        route_miles = Decimal(str(route.distance_meters)) / METERS_PER_MILE
        fuel_plan = optimize_fuel_plan(route_miles, candidates)
        calculation = RoutePlanResult(
            start=resolved_start,
            finish=resolved_finish,
            route=route,
            fuel_plan=fuel_plan,
        )
        return RoutePlan.objects.create(
            start=start,
            finish=finish,
            result=_build_result(calculation),
        )

    @staticmethod
    def _validate_us(location: ResolvedLocation) -> None:
        """Reject a provider result outside the United States."""
        if location.country_code != "us":
            raise LocationOutsideUSA()


def _build_result(route_plan: RoutePlanResult) -> dict[str, Any]:
    """Build the JSON result persisted on a route plan."""
    fuel = route_plan.fuel_plan
    return {
        "resolved_start": _location_data(route_plan.start),
        "resolved_finish": _location_data(route_plan.finish),
        "route": {
            "distance_miles": _rounded_float(
                Decimal(str(route_plan.route.distance_meters)) / METERS_PER_MILE,
                "0.01",
            ),
            "duration_minutes": _rounded_float(
                Decimal(str(route_plan.route.duration_seconds)) / Decimal("60"),
                "0.1",
            ),
        },
        "fuel": {
            "efficiency_mpg": int(EFFICIENCY_MPG),
            "tank_capacity_gallons": int(TANK_CAPACITY_GALLONS),
            "starting_fuel_gallons": int(TANK_CAPACITY_GALLONS),
            "consumed_gallons": _rounded_float(fuel.consumed_gallons, "0.001"),
            "purchased_gallons": _rounded_float(fuel.purchased_gallons, "0.001"),
            "total_cost_usd": str(fuel.total_cost),
        },
        "stops": [_stop_data(stop) for stop in fuel.stops],
        "map": _map_data(route_plan),
        "attribution": route_plan.route.attribution,
    }


def _location_data(location: ResolvedLocation) -> dict[str, Any]:
    """Convert a resolved location into JSON-safe values."""
    return {
        "query": location.query,
        "formatted": location.formatted,
        "latitude": location.latitude,
        "longitude": location.longitude,
    }


def _stop_data(stop: FuelStop) -> dict[str, Any]:
    """Convert one optimized stop into JSON-safe values."""
    return {
        "station_id": stop.station.station.opis_id,
        "name": stop.station.station.name,
        "address": stop.station.station.address,
        "city": stop.station.station.city,
        "state": stop.station.station.state,
        "retail_price_usd_per_gallon": str(stop.station.station.retail_price),
        "route_mile": _rounded_float(stop.station.route_mile, "0.01"),
        "distance_from_route_miles": _rounded_float(
            stop.station.distance_from_route_miles,
            "0.01",
        ),
        "gallons_purchased": _rounded_float(stop.gallons_purchased, "0.001"),
        "purchase_cost_usd": str(stop.purchase_cost.quantize(Decimal("0.01"))),
    }


def _map_data(route_plan: RoutePlanResult) -> dict[str, Any]:
    """Build the persisted GeoJSON feature collection."""
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": route_plan.route.geometry,
            "properties": {"kind": "route"},
        }
    ]
    features.extend(_stop_feature(stop) for stop in route_plan.fuel_plan.stops)
    return {"type": "FeatureCollection", "features": features}


def _stop_feature(stop: FuelStop) -> dict[str, Any]:
    """Build one GeoJSON feature for a selected fuel stop."""
    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [
                float(stop.station.station.longitude),
                float(stop.station.station.latitude),
            ],
        },
        "properties": {
            "kind": "fuel_stop",
            "station_id": stop.station.station.opis_id,
            "gallons_purchased": float(stop.gallons_purchased),
        },
    }


def _rounded_float(value: Decimal, quantum: str) -> float:
    """Round a decimal for JSON-safe persistence."""
    return float(value.quantize(Decimal(quantum), rounding=ROUND_HALF_UP))


def find_stations_along_route(
    stations: Iterable[FuelStation],
    coordinates: Sequence[tuple[float, float]],
) -> list[StationOnRoute]:
    """Project geocoded stations and keep those inside the route corridor."""
    projector = _RouteProjector(coordinates)
    matches: list[StationOnRoute] = []
    for station in stations:
        projection = projector.project(float(station.longitude), float(station.latitude))
        if projection is None:
            continue
        matches.append(
            StationOnRoute(
                station=station,
                route_mile=Decimal(str(projection.route_mile)),
                distance_from_route_miles=Decimal(str(projection.distance_from_route_miles)),
            )
        )
    return sorted(
        matches,
        key=lambda candidate: (
            candidate.route_mile,
            candidate.station.retail_price,
            candidate.station.opis_id,
        ),
    )


def optimize_fuel_plan(
    route_miles: Decimal,
    stations: list[StationOnRoute],
) -> FuelPlan:
    """Compute the minimum-cost purchases along a fixed route."""
    candidates = sorted(
        (station for station in stations if Decimal("0") <= station.route_mile <= route_miles),
        key=lambda station: (
            station.route_mile,
            station.station.retail_price,
            station.station.opis_id,
        ),
    )
    _validate_reachability(route_miles, candidates)
    next_cheaper = _next_no_more_expensive(candidates)
    current_fuel = TANK_CAPACITY_GALLONS
    previous_mile = Decimal("0")
    stops: list[FuelStop] = []

    for index, station in enumerate(candidates):
        current_fuel -= (station.route_mile - previous_mile) / EFFICIENCY_MPG
        cheaper_index = next_cheaper[index]
        if (
            cheaper_index is not None
            and candidates[cheaper_index].route_mile - station.route_mile <= MAX_RANGE_MILES
        ):
            target_miles = candidates[cheaper_index].route_mile - station.route_mile
        else:
            target_miles = min(MAX_RANGE_MILES, route_miles - station.route_mile)
        target_fuel = target_miles / EFFICIENCY_MPG
        gallons = max(Decimal("0"), target_fuel - current_fuel)
        if gallons:
            stops.append(
                FuelStop(
                    station=station,
                    gallons_purchased=gallons,
                    purchase_cost=gallons * station.station.retail_price,
                )
            )
            current_fuel += gallons
        previous_mile = station.route_mile

    purchased = sum((stop.gallons_purchased for stop in stops), Decimal("0"))
    total_cost = sum((stop.purchase_cost for stop in stops), Decimal("0"))
    return FuelPlan(
        stops=tuple(stops),
        consumed_gallons=route_miles / EFFICIENCY_MPG,
        purchased_gallons=purchased,
        total_cost=total_cost.quantize(MONEY_QUANTUM),
    )


def _validate_reachability(
    route_miles: Decimal,
    stations: list[StationOnRoute],
) -> None:
    """Ensure no consecutive route points exceed vehicle range."""
    points = [Decimal("0"), *(station.route_mile for station in stations), route_miles]
    for start, finish in pairwise(points):
        if finish - start > MAX_RANGE_MILES:
            raise FuelPlanInfeasible()


def _next_no_more_expensive(stations: list[StationOnRoute]) -> list[int | None]:
    """Find each station's next no-more-expensive station in linear time."""
    result: list[int | None] = [None] * len(stations)
    stack: list[int] = []
    for index in range(len(stations) - 1, -1, -1):
        while (
            stack
            and stations[stack[-1]].station.retail_price > stations[index].station.retail_price
        ):
            stack.pop()
        result[index] = stack[-1] if stack else None
        stack.append(index)
    return result


def _route_coordinates(geometry: dict[str, Any]) -> list[tuple[float, float]]:
    """Normalize provider LineString variants into one coordinate list."""
    geometry_type = geometry.get("type")
    raw_coordinates = geometry.get("coordinates")
    if geometry_type == "LineString" and isinstance(raw_coordinates, list):
        coordinates = raw_coordinates
    elif geometry_type == "MultiLineString" and isinstance(raw_coordinates, list):
        coordinates = []
        for line in raw_coordinates:
            if coordinates and line and coordinates[-1] == line[0]:
                coordinates.extend(line[1:])
            else:
                coordinates.extend(line)
    else:
        raise ProviderError()
    if len(coordinates) < 2:
        raise ProviderError()
    try:
        return [(float(point[0]), float(point[1])) for point in coordinates]
    except (IndexError, TypeError, ValueError) as exc:
        raise ProviderError() from exc


@dataclass(frozen=True)
class _Projection:
    """Hold the nearest position and offset on a route."""

    route_mile: float
    distance_from_route_miles: float


@dataclass(frozen=True)
class _RouteSegment:
    """Hold one route segment and its cumulative distance."""

    start_longitude: float
    start_latitude: float
    end_longitude: float
    end_latitude: float
    cumulative_miles: float
    length_miles: float


class _RouteProjector:
    """Project nearby coordinates onto a route using a one-degree grid."""

    def __init__(self, coordinates: Sequence[tuple[float, float]]) -> None:
        """Build a small in-memory index of route segments."""
        if len(coordinates) < 2:
            raise ValueError("A route needs at least two coordinates.")
        self._segments: list[_RouteSegment] = []
        self._grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        cumulative = 0.0
        for start, end in pairwise(coordinates):
            length = _haversine_miles(start[0], start[1], end[0], end[1])
            segment = _RouteSegment(start[0], start[1], end[0], end[1], cumulative, length)
            self._segments.append(segment)
            self._index_segment(len(self._segments) - 1, segment)
            cumulative += length

    def project(self, longitude: float, latitude: float) -> _Projection | None:
        """Return the closest route projection inside the fuel corridor."""
        indices = self._grid.get(_cell(longitude, latitude), ())
        best: _Projection | None = None
        for index in indices:
            projection = _project_onto_segment(longitude, latitude, self._segments[index])
            if best is None or (
                projection.distance_from_route_miles < best.distance_from_route_miles
            ):
                best = projection
        if best is None or best.distance_from_route_miles > CORRIDOR_MILES:
            return None
        return best

    def _index_segment(self, index: int, segment: _RouteSegment) -> None:
        """Add an expanded segment bounding box to grid cells."""
        latitude_margin = CORRIDOR_MILES / LATITUDE_MILES_PER_DEGREE
        latitude_for_scale = max(abs(segment.start_latitude), abs(segment.end_latitude))
        longitude_scale = max(
            LONGITUDE_MILES_PER_DEGREE * math.cos(math.radians(latitude_for_scale)),
            10.0,
        )
        longitude_margin = CORRIDOR_MILES / longitude_scale
        minimum_x = math.floor(
            min(segment.start_longitude, segment.end_longitude) - longitude_margin
        )
        maximum_x = math.floor(
            max(segment.start_longitude, segment.end_longitude) + longitude_margin
        )
        minimum_y = math.floor(min(segment.start_latitude, segment.end_latitude) - latitude_margin)
        maximum_y = math.floor(max(segment.start_latitude, segment.end_latitude) + latitude_margin)
        for x in range(minimum_x, maximum_x + 1):
            for y in range(minimum_y, maximum_y + 1):
                self._grid[(x, y)].append(index)


def _cell(longitude: float, latitude: float) -> tuple[int, int]:
    """Return the one-degree grid cell containing a coordinate."""
    return math.floor(longitude), math.floor(latitude)


def _haversine_miles(
    start_longitude: float,
    start_latitude: float,
    end_longitude: float,
    end_latitude: float,
) -> float:
    """Calculate great-circle distance between two coordinates."""
    latitude_delta = math.radians(end_latitude - start_latitude)
    longitude_delta = math.radians(end_longitude - start_longitude)
    start_latitude_radians = math.radians(start_latitude)
    end_latitude_radians = math.radians(end_latitude)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(start_latitude_radians)
        * math.cos(end_latitude_radians)
        * math.sin(longitude_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(haversine)))


def _project_onto_segment(
    longitude: float,
    latitude: float,
    segment: _RouteSegment,
) -> _Projection:
    """Project a coordinate onto one route segment."""
    center_latitude = (latitude + segment.start_latitude + segment.end_latitude) / 3
    longitude_scale = LONGITUDE_MILES_PER_DEGREE * math.cos(math.radians(center_latitude))
    point_x = (longitude - segment.start_longitude) * longitude_scale
    point_y = (latitude - segment.start_latitude) * LATITUDE_MILES_PER_DEGREE
    segment_x = (segment.end_longitude - segment.start_longitude) * longitude_scale
    segment_y = (segment.end_latitude - segment.start_latitude) * LATITUDE_MILES_PER_DEGREE
    squared_length = segment_x * segment_x + segment_y * segment_y
    fraction = (
        0.0 if squared_length == 0 else (point_x * segment_x + point_y * segment_y) / squared_length
    )
    fraction = min(1.0, max(0.0, fraction))
    offset_x = point_x - fraction * segment_x
    offset_y = point_y - fraction * segment_y
    return _Projection(
        route_mile=segment.cumulative_miles + fraction * segment.length_miles,
        distance_from_route_miles=math.hypot(offset_x, offset_y),
    )
