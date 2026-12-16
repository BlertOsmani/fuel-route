"""Custom Django model managers for fuel stations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models

if TYPE_CHECKING:
    from fuel_routes.models import FuelStation


class FuelStationManager(models.Manager["FuelStation"]):
    """Provide database queries for fuel stations."""

    def geocoded(self) -> models.QuerySet[FuelStation]:
        """Return stations with coordinates accepted for route planning."""
        return self.get_queryset().filter(
            geocode_status="matched",
            latitude__isnull=False,
            longitude__isnull=False,
        )
