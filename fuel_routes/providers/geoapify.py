"""Geoapify implementation of geocoding and driving-route operations."""

import hashlib
from dataclasses import asdict
from typing import Any

import httpx
from django.conf import settings
from django.core.cache import cache

from fuel_routes.exceptions import LocationNotFound, ProviderError, RouteInfeasible
from fuel_routes.services import ResolvedLocation, RouteData

GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
ROUTE_URL = "https://api.geoapify.com/v1/routing"


class GeoapifyProvider:
    """Access Geoapify's free geocoding and routing endpoints."""

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        cache_backend: Any = cache,
    ) -> None:
        """Initialize the provider with injectable HTTP and cache clients."""
        self._api_key = api_key
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(
                connect=settings.PROVIDER_CONNECT_TIMEOUT_SECONDS,
                read=settings.PROVIDER_READ_TIMEOUT_SECONDS,
                write=settings.PROVIDER_READ_TIMEOUT_SECONDS,
                pool=settings.PROVIDER_CONNECT_TIMEOUT_SECONDS,
            )
        )
        self._cache = cache_backend

    def geocode(self, query: str) -> ResolvedLocation:
        """Resolve and cache one user-supplied location."""
        key = self._key("geocode", query.casefold().strip())
        cached = self._cache.get(key)
        if cached:
            return ResolvedLocation(**cached)
        payload = self._get(
            GEOCODE_URL,
            {"text": query, "limit": 1, "format": "json"},
        )
        results = payload["results"]
        if not results:
            raise LocationNotFound()
        result = results[0]
        location = ResolvedLocation(
            query=query,
            formatted=result["formatted"],
            latitude=float(result["lat"]),
            longitude=float(result["lon"]),
            country_code=str(result.get("country_code", "")).lower(),
        )
        self._cache.set(key, asdict(location), timeout=30 * 86_400)
        return location

    def route(self, start: ResolvedLocation, finish: ResolvedLocation) -> RouteData:
        """Fetch and cache one driving route."""
        waypoint_key = (
            f"{start.latitude:.6f},{start.longitude:.6f}|"
            f"{finish.latitude:.6f},{finish.longitude:.6f}"
        )
        key = self._key("route", waypoint_key)
        cached = self._cache.get(key)
        if cached:
            return RouteData(**cached)
        payload = self._get(
            ROUTE_URL,
            {"waypoints": waypoint_key, "mode": "drive", "format": "geojson"},
        )
        features = payload["features"]
        if not features:
            raise RouteInfeasible()
        feature = features[0]
        properties = feature["properties"]
        route = RouteData(
            geometry=feature["geometry"],
            distance_meters=float(properties["distance"]),
            duration_seconds=float(properties["time"]),
            attribution="Powered by Geoapify; © OpenStreetMap contributors",
        )
        self._cache.set(key, asdict(route), timeout=86_400)
        return route

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """Perform one provider request and normalize transport failures."""
        try:
            response = self._client.get(url, params={**params, "apiKey": self._api_key})
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError() from exc

    @staticmethod
    def _key(kind: str, value: str) -> str:
        """Build a stable cache key without exposing user input."""
        digest = hashlib.sha256(f"geoapify:v1:{kind}:{value}".encode()).hexdigest()
        return f"fuel-route:{kind}:{digest}"
