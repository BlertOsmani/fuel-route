from decimal import Decimal

import pytest

from fuel_routes.exceptions import FuelPlanInfeasible
from fuel_routes.models import FuelStation
from fuel_routes.services import StationOnRoute, optimize_fuel_plan


def station(station_id: int, mile: str, price: str) -> StationOnRoute:
    model = FuelStation(
        opis_id=station_id,
        rack_id=station_id,
        name=f"Station {station_id}",
        address="I-80",
        city="Example",
        state="NE",
        retail_price=Decimal(price),
        longitude=Decimal("-100"),
        latitude=Decimal("40"),
    )
    return StationOnRoute(
        station=model,
        distance_from_route_miles=Decimal("0.2"),
        route_mile=Decimal(mile),
    )


def test_short_route_needs_no_stop() -> None:
    plan = optimize_fuel_plan(Decimal("400"), [])

    assert plan.stops == ()
    assert plan.consumed_gallons == Decimal("40")
    assert plan.purchased_gallons == Decimal("0")
    assert plan.total_cost == Decimal("0.00")


def test_multiple_stops_use_partial_fill_before_cheaper_station() -> None:
    plan = optimize_fuel_plan(
        Decimal("1200"),
        [station(1, "400", "4.00"), station(2, "700", "3.00"), station(3, "950", "5.00")],
    )

    assert [stop.station.station.opis_id for stop in plan.stops] == [1, 2]
    assert [stop.gallons_purchased for stop in plan.stops] == [Decimal("20"), Decimal("50")]
    assert plan.purchased_gallons == Decimal("70")
    assert plan.total_cost == Decimal("230.00")


def test_equal_price_defers_purchase_to_later_station() -> None:
    plan = optimize_fuel_plan(
        Decimal("700"),
        [station(1, "300", "3.00"), station(2, "450", "3.00")],
    )

    assert [stop.station.station.opis_id for stop in plan.stops] == [2]
    assert plan.stops[0].gallons_purchased == Decimal("20")


def test_cheaper_station_requires_partial_purchase_at_expensive_station() -> None:
    plan = optimize_fuel_plan(
        Decimal("900"),
        [station(1, "300", "4.00"), station(2, "600", "3.00")],
    )

    assert [stop.gallons_purchased for stop in plan.stops] == [Decimal("10"), Decimal("30")]
    assert plan.total_cost == Decimal("130.00")


@pytest.mark.parametrize("distance", ["500.001", "800"])
def test_route_without_reachable_station_is_infeasible(distance: str) -> None:
    with pytest.raises(FuelPlanInfeasible):
        optimize_fuel_plan(Decimal(distance), [])


def test_gap_after_station_is_infeasible() -> None:
    with pytest.raises(FuelPlanInfeasible):
        optimize_fuel_plan(Decimal("1100"), [station(1, "400", "3.00")])
