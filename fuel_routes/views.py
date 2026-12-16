"""HTTP views for the fuel-route API."""

from functools import lru_cache

from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from fuel_routes.exceptions import DomainError, ProviderError
from fuel_routes.models import FuelStation, RoutePlan
from fuel_routes.providers.geoapify import GeoapifyProvider
from fuel_routes.serializers import RoutePlanSerializer
from fuel_routes.services import CreateRoutePlan

DOMAIN_ERROR_STATUS = {ProviderError: status.HTTP_502_BAD_GATEWAY}


class RoutePlanningAPIException(APIException):
    """Adapt an application error to DRF at the HTTP boundary."""

    def __init__(self, error: DomainError) -> None:
        """Initialize a DRF exception with the mapped HTTP status."""
        self.status_code = DOMAIN_ERROR_STATUS.get(
            type(error), status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        super().__init__(detail=str(error))


@lru_cache(maxsize=1)
def build_route_plan_service() -> CreateRoutePlan:
    """Build and reuse the route-planning use case."""
    return CreateRoutePlan(
        provider=GeoapifyProvider(settings.GEOAPIFY_API_KEY),
        stations=FuelStation.objects,
    )


class FuelRoutePlanViewSet(ModelViewSet):
    """Create and read persisted route-plan resources."""

    http_method_names = ("get", "post", "head", "options")
    queryset = RoutePlan.objects.all()
    serializer_class = RoutePlanSerializer

    def handle_exception(self, exc: Exception) -> Response:
        """Adapt application failures before delegating to DRF."""
        if isinstance(exc, DomainError):
            exc = RoutePlanningAPIException(exc)
        return super().handle_exception(exc)

    def perform_create(self, serializer: RoutePlanSerializer) -> None:
        """Delegate route-plan creation to the application service."""
        serializer.instance = build_route_plan_service().create(**serializer.validated_data)
