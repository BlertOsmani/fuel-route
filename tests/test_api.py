from unittest.mock import Mock, patch

import pytest
from rest_framework.test import APIClient

from fuel_routes.exceptions import (
    FuelPlanInfeasible,
    LocationNotFound,
    ProviderError,
)
from fuel_routes.models import RoutePlan
from fuel_routes.serializers import RoutePlanSerializer


def test_swagger_documentation_is_available() -> None:
    response = APIClient().get("/api/docs/")

    assert response.status_code == 200
    assert b"SwaggerUIBundle" in response.content


def successful_result() -> dict[str, object]:
    """Return a valid persisted result for API boundary tests."""
    return {
        "resolved_start": {
            "query": "Chicago, IL",
            "formatted": "Chicago, IL, USA",
            "latitude": 41.88,
            "longitude": -87.63,
        },
        "resolved_finish": {
            "query": "Denver, CO",
            "formatted": "Denver, CO, USA",
            "latitude": 39.74,
            "longitude": -104.99,
        },
        "route": {"distance_miles": 600.0, "duration_minutes": 600.0},
        "fuel": {
            "efficiency_mpg": 10,
            "tank_capacity_gallons": 50,
            "starting_fuel_gallons": 50,
            "consumed_gallons": 60.0,
            "purchased_gallons": 10.0,
            "total_cost_usd": "30.07",
        },
        "stops": [
            {
                "station_id": 7,
                "name": "Woodshed",
                "address": "I-44 Exit 283",
                "city": "Big Cabin",
                "state": "OK",
                "retail_price_usd_per_gallon": "3.00733333",
                "route_mile": 450.0,
                "distance_from_route_miles": 0.25,
                "gallons_purchased": 10.0,
                "purchase_cost_usd": "30.07",
            }
        ],
        "map": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-87.63, 41.88], [-104.99, 39.74]],
                    },
                    "properties": {"kind": "route"},
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-95.22, 36.54]},
                    "properties": {
                        "kind": "fuel_stop",
                        "station_id": 7,
                        "gallons_purchased": 10.0,
                    },
                },
            ],
        },
        "attribution": "Powered by Geoapify",
    }


def test_calculated_fields_are_read_only() -> None:
    serializer = RoutePlanSerializer(
        data={
            "start": "Chicago, IL",
            "finish": "Denver, CO",
            "fuel": {"total_cost_usd": "0.01"},
            "attribution": "client supplied",
        }
    )

    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data == {
        "start": "Chicago, IL",
        "finish": "Denver, CO",
    }


@pytest.mark.django_db
def test_success_response_has_literal_contract_and_can_be_retrieved() -> None:
    route_plan = RoutePlan.objects.create(
        start="Chicago, IL",
        finish="Denver, CO",
        result=successful_result(),
    )
    service = Mock()
    service.create.return_value = route_plan

    with patch("fuel_routes.views.build_route_plan_service", return_value=service):
        response = APIClient().post(
            "/api/v1/routes/fuel-plan",
            {"start": "Chicago, IL", "finish": "Denver, CO"},
            format="json",
        )

    assert response.status_code == 201
    created_body = response.json()
    plan_id = created_body["id"]
    assert plan_id == route_plan.id
    body = created_body.copy()
    body.pop("id")
    assert body.pop("created_at")
    assert body == {
        "start": "Chicago, IL",
        "finish": "Denver, CO",
        **successful_result(),
    }
    service.create.assert_called_once_with(start="Chicago, IL", finish="Denver, CO")
    retrieve_response = APIClient().get(f"/api/v1/routes/fuel-plan/{plan_id}")

    assert retrieve_response.status_code == 200
    assert retrieve_response.json() == created_body

    list_response = APIClient().get("/api/v1/routes/fuel-plan")

    assert list_response.status_code == 200
    assert list_response.json() == [created_body]


def test_validation_error_uses_drf_error_shape() -> None:
    response = APIClient().post(
        "/api/v1/routes/fuel-plan",
        {"start": "Chicago, IL", "finish": "chicago, il"},
        format="json",
    )

    assert response.status_code == 400
    assert response.json() == {"non_field_errors": ["Start and finish must be different."]}


def test_domain_error_uses_drf_error_shape() -> None:
    service = Mock()
    service.create.side_effect = LocationNotFound()

    with patch("fuel_routes.views.build_route_plan_service", return_value=service):
        response = APIClient().post(
            "/api/v1/routes/fuel-plan",
            {"start": "Atlantis", "finish": "Denver, CO"},
            format="json",
        )

    assert response.status_code == 422
    assert response.json() == {"detail": "A location could not be resolved."}


@pytest.mark.parametrize(
    ("exception", "status_code", "message"),
    [
        (
            FuelPlanInfeasible(),
            422,
            "The route contains a gap beyond the vehicle's 500-mile range.",
        ),
        (
            ProviderError(),
            502,
            "The routing provider request failed.",
        ),
    ],
)
def test_drf_handles_domain_api_exceptions(
    exception: Exception,
    status_code: int,
    message: str,
) -> None:
    service = Mock()
    service.create.side_effect = exception

    with patch("fuel_routes.views.build_route_plan_service", return_value=service):
        response = APIClient().post(
            "/api/v1/routes/fuel-plan",
            {"start": "Chicago, IL", "finish": "Denver, CO"},
            format="json",
        )

    assert response.status_code == status_code
    assert response.json() == {"detail": message}
