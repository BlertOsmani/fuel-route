import httpx
import pytest

from fuel_routes.exceptions import ProviderError
from fuel_routes.providers.geoapify import GeoapifyProvider
from fuel_routes.services import ResolvedLocation


class MemoryCache:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get(self, key: str) -> object | None:
        return self.values.get(key)

    def set(self, key: str, value: object, timeout: int) -> None:
        self.values[key] = value


def test_geocode_cache_avoids_second_provider_call() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "formatted": "Chicago, IL, USA",
                        "lat": 41.88,
                        "lon": -87.63,
                        "country_code": "us",
                    }
                ]
            },
        )

    provider = GeoapifyProvider(
        "free-test-key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        cache_backend=MemoryCache(),
    )

    first = provider.geocode("Chicago, IL")
    second = provider.geocode("Chicago, IL")

    assert first == second
    assert calls == 1


def test_route_uses_one_provider_call() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "features": [
                    {
                        "geometry": {"type": "LineString", "coordinates": [[-87, 41], [-86, 42]]},
                        "properties": {"distance": 1000, "time": 120},
                    }
                ]
            },
        )

    provider = GeoapifyProvider(
        "free-test-key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        cache_backend=MemoryCache(),
    )
    start = ResolvedLocation("a", "A", 41, -87, "us")
    finish = ResolvedLocation("b", "B", 42, -86, "us")

    route = provider.route(start, finish)

    assert route.distance_meters == 1000
    assert calls == 1


def test_provider_http_failure_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    provider = GeoapifyProvider(
        "free-test-key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        cache_backend=MemoryCache(),
    )

    with pytest.raises(ProviderError):
        provider.geocode("Chicago, IL")
