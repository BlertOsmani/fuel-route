from pathlib import Path
from unittest.mock import Mock

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone

from fuel_routes.models import FuelStation, GeocodeBatch, RoutePlan
from fuel_routes.services import (
    CreateRoutePlan,
    ResolvedLocation,
    RouteData,
    find_stations_along_route,
)

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


@pytest.mark.django_db
def test_import_command_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "stations.csv"
    path.write_text(
        HEADER
        + "7,Woodshed,I-44 Exit 283,Big Cabin,OK,307,3.100\n"
        + "7,Woodshed,I-44 Exit 283,Big Cabin,OK,307,3.300\n",
        encoding="utf-8",
    )

    call_command("import_fuel_stations", path, skip_geocoding=True)
    call_command("import_fuel_stations", path, skip_geocoding=True)

    assert FuelStation.objects.count() == 1
    station = FuelStation.objects.get()
    assert station.opis_id == 7
    assert str(station.retail_price) == "3.20000000"
    assert station.source_row_count == 2


@pytest.mark.django_db
def test_fuel_station_geocode_status_is_computed() -> None:
    station = FuelStation.objects.create(
        opis_id=7,
        rack_id=307,
        name="Woodshed",
        address="I-44 Exit 283",
        city="Big Cabin",
        state="OK",
        retail_price="3.10",
    )
    assert station.geocode_status == FuelStation.GeocodeStatus.PENDING

    station.geocoded_at = timezone.now()
    station.save(update_fields=("geocoded_at",))
    station.refresh_from_db()
    assert station.geocode_status == FuelStation.GeocodeStatus.REJECTED

    station.latitude = "36.54"
    station.longitude = "-95.22"
    station.save(update_fields=("latitude", "longitude"))
    station.refresh_from_db()
    assert station.geocode_status == FuelStation.GeocodeStatus.MATCHED
    assert FuelStation.objects.geocoded().get() == station


@pytest.mark.django_db
def test_geocode_batch_status_is_computed() -> None:
    batch = GeocodeBatch.objects.create(
        provider_job_id="job-1",
        source_fingerprint="a" * 64,
        queries=[{"query": "Woodshed, Big Cabin, OK", "station_ids": [7]}],
    )
    assert batch.status == GeocodeBatch.Status.PENDING

    batch.completed_at = timezone.now()
    batch.save(update_fields=("completed_at",))
    batch.refresh_from_db()
    assert batch.status == GeocodeBatch.Status.COMPLETE
    assert GeocodeBatch.objects.filter(status=GeocodeBatch.Status.COMPLETE).get() == batch


@pytest.mark.django_db
def test_projection_service_returns_only_stations_inside_route_corridor() -> None:
    FuelStation.objects.create(
        opis_id=7,
        rack_id=307,
        name="Near",
        address="I-44",
        city="Big Cabin",
        state="OK",
        retail_price="3.10",
        longitude="-95.22",
        latitude="36.54",
    )
    FuelStation.objects.create(
        opis_id=8,
        rack_id=308,
        name="Far",
        address="US-1",
        city="Elsewhere",
        state="OK",
        retail_price="2.90",
        longitude="-96.50",
        latitude="35.00",
    )

    stations = find_stations_along_route(
        FuelStation.objects.geocoded(),
        [(-95.3, 36.5), (-95.1, 36.6)],
    )

    assert len(stations) == 1
    assert stations[0].station.opis_id == 7
    assert stations[0].route_mile > 0
    assert stations[0].distance_from_route_miles < 1


@pytest.mark.django_db
def test_route_planning_service_calculates_and_persists_route_plan() -> None:
    provider = Mock()
    provider.geocode.side_effect = [
        ResolvedLocation("Chicago, IL", "Chicago, IL, USA", 41.88, -87.63, "us"),
        ResolvedLocation("Detroit, MI", "Detroit, MI, USA", 42.33, -83.05, "us"),
    ]
    provider.route.return_value = RouteData(
        geometry={
            "type": "LineString",
            "coordinates": [[-87.63, 41.88], [-83.05, 42.33]],
        },
        distance_meters=643737.6,
        duration_seconds=21600,
        attribution="Powered by Geoapify",
    )
    service = CreateRoutePlan(provider=provider, stations=FuelStation.objects)

    route_plan = service.create(start="Chicago, IL", finish="Detroit, MI")

    assert route_plan == RoutePlan.objects.get()
    assert route_plan.start == "Chicago, IL"
    assert route_plan.finish == "Detroit, MI"
    assert route_plan.result["route"] == {
        "distance_miles": 400.0,
        "duration_minutes": 360.0,
    }
    assert route_plan.result["fuel"]["total_cost_usd"] == "0.00"
    assert route_plan.result["stops"] == []


@pytest.mark.django_db
def test_geocode_batch_queries_are_validated_by_json_schema() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        GeocodeBatch.objects.create(
            provider_job_id="job-1",
            source_fingerprint="a" * 64,
            queries=[{"query": "Chicago", "station_ids": []}],
        )

    assert not GeocodeBatch.objects.exists()


@pytest.mark.django_db
def test_route_plan_result_is_validated_by_json_schema() -> None:
    with pytest.raises(ValidationError, match="resolved_start"):
        RoutePlan.objects.create(
            start="Chicago, IL",
            finish="Denver, CO",
            result={"attribution": "test"},
        )

    assert not RoutePlan.objects.exists()
