"""Persisted database models for the fuel-routes application."""

from typing import Any

from computedfields.models import ComputedFieldsModel, computed
from django.core.exceptions import ValidationError
from django.db import models
from jsonschema import validate
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from fuel_routes.managers import FuelStationManager

US_STATE_CODES = (
    "AK",
    "AL",
    "AR",
    "AZ",
    "CA",
    "CO",
    "CT",
    "DC",
    "DE",
    "FL",
    "GA",
    "HI",
    "IA",
    "ID",
    "IL",
    "IN",
    "KS",
    "KY",
    "LA",
    "MA",
    "MD",
    "ME",
    "MI",
    "MN",
    "MO",
    "MS",
    "MT",
    "NC",
    "ND",
    "NE",
    "NH",
    "NJ",
    "NM",
    "NV",
    "NY",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VA",
    "VT",
    "WA",
    "WI",
    "WV",
    "WY",
)


class FuelStation(ComputedFieldsModel):
    """Store one normalized US fuel station and its latest known price."""

    class GeocodeStatus(models.TextChoices):
        """Describe station coordinate preparation state."""

        PENDING = "pending", "Pending"
        MATCHED = "matched", "Matched"
        REJECTED = "rejected", "Rejected"

    opis_id = models.PositiveIntegerField(primary_key=True)
    rack_id = models.PositiveIntegerField()
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=150)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    retail_price = models.DecimalField(max_digits=10, decimal_places=8)
    source_row_count = models.PositiveSmallIntegerField(default=1)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    geocode_confidence = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    geocode_match_type = models.CharField(max_length=30, blank=True)
    geocoded_at = models.DateTimeField(null=True, blank=True)

    @computed(
        models.CharField(
            max_length=8,
            choices=GeocodeStatus.choices,
            default=GeocodeStatus.PENDING,
        ),
        depends=[["self", ["latitude", "longitude", "geocoded_at"]]],
    )
    def geocode_status(self) -> GeocodeStatus:
        """Derive coordinate preparation status from persisted facts."""
        if self.latitude is not None and self.longitude is not None:
            return self.GeocodeStatus.MATCHED
        if self.geocoded_at is not None:
            return self.GeocodeStatus.REJECTED
        return self.GeocodeStatus.PENDING

    objects = FuelStationManager()

    class Meta:
        """Define station indexes, constraints, and ordering."""

        indexes = [models.Index(fields=("geocode_status",), name="fuel_routes_geocode_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(retail_price__gt=0),
                name="station_price_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=US_STATE_CODES),
                name="station_state_is_us",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        geocode_status="matched",
                        latitude__isnull=False,
                        longitude__isnull=False,
                    )
                    | ~models.Q(geocode_status="matched")
                ),
                name="matched_station_has_location",
            ),
            models.CheckConstraint(
                condition=models.Q(latitude__isnull=True)
                | models.Q(latitude__gte=-90, latitude__lte=90),
                name="station_latitude_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__isnull=True)
                | models.Q(longitude__gte=-180, longitude__lte=180),
                name="station_longitude_valid",
            ),
        ]
        ordering = ("opis_id",)

    def __str__(self) -> str:
        """Return a concise station label."""
        return f"{self.name} ({self.opis_id})"


class GeocodeBatch(ComputedFieldsModel):
    """Track one resumable Geoapify batch-geocoding job."""

    class Status(models.TextChoices):
        """Describe external batch processing state."""

        PENDING = "pending", "Pending"
        COMPLETE = "complete", "Complete"

    provider_job_id = models.CharField(max_length=64, unique=True)
    source_fingerprint = models.CharField(max_length=64, db_index=True)
    queries = models.JSONField()
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @computed(
        models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING),
        depends=[["self", ["completed_at"]]],
    )
    def status(self) -> Status:
        """Derive provider-job status from its completion timestamp."""
        if self.completed_at is not None:
            return self.Status.COMPLETE
        return self.Status.PENDING

    @property
    def queries_schema(self) -> dict[str, Any]:
        """Return the overridable schema for persisted provider queries."""
        return {
            "type": "array",
            "minItems": 1,
            "maxItems": 1000,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["query", "station_ids"],
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                    "station_ids": {
                        "type": "array",
                        "minItems": 1,
                        "uniqueItems": True,
                        "items": {"type": "integer", "minimum": 1},
                    },
                },
            },
        }

    def validate_queries_schema(self) -> None:
        """Validate the query-to-station mapping owned by this model."""
        validate(self.queries, self.queries_schema)

    def save(self, *args, **kwargs) -> None:
        """Validate durable provider-job metadata before persistence."""
        try:
            self.validate_queries_schema()
        except JsonSchemaValidationError as error:
            raise ValidationError({"queries": error.message}) from error
        super().save(*args, **kwargs)


class RoutePlan(models.Model):
    """Persist a route-plan request and its calculated result."""

    start = models.CharField(max_length=250)
    finish = models.CharField(max_length=250)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Return the newest route plans first."""

        ordering = ("-created_at",)

    @property
    def result_schema(self) -> dict[str, Any]:
        """Return the overridable schema for the persisted result."""
        return {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "resolved_start",
                "resolved_finish",
                "route",
                "fuel",
                "stops",
                "map",
                "attribution",
            ],
            "properties": {
                "resolved_start": {"$ref": "#/$defs/location"},
                "resolved_finish": {"$ref": "#/$defs/location"},
                "route": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["distance_miles", "duration_minutes"],
                    "properties": {
                        "distance_miles": {"type": "number", "minimum": 0},
                        "duration_minutes": {"type": "number", "minimum": 0},
                    },
                },
                "fuel": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "efficiency_mpg",
                        "tank_capacity_gallons",
                        "starting_fuel_gallons",
                        "consumed_gallons",
                        "purchased_gallons",
                        "total_cost_usd",
                    ],
                    "properties": {
                        "efficiency_mpg": {"type": "integer", "const": 10},
                        "tank_capacity_gallons": {"type": "integer", "const": 50},
                        "starting_fuel_gallons": {"type": "integer", "const": 50},
                        "consumed_gallons": {"type": "number", "minimum": 0},
                        "purchased_gallons": {"type": "number", "minimum": 0},
                        "total_cost_usd": {"type": "string", "pattern": r"^\d+\.\d{2}$"},
                    },
                },
                "stops": {"type": "array", "items": {"$ref": "#/$defs/stop"}},
                "map": {
                    "type": "object",
                    "required": ["type", "features"],
                    "properties": {
                        "type": {"const": "FeatureCollection"},
                        "features": {"type": "array", "minItems": 1},
                    },
                },
                "attribution": {"type": "string", "minLength": 1},
            },
            "$defs": {
                "location": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["query", "formatted", "latitude", "longitude"],
                    "properties": {
                        "query": {"type": "string", "minLength": 1},
                        "formatted": {"type": "string", "minLength": 1},
                        "latitude": {"type": "number", "minimum": -90, "maximum": 90},
                        "longitude": {"type": "number", "minimum": -180, "maximum": 180},
                    },
                },
                "stop": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "station_id",
                        "name",
                        "address",
                        "city",
                        "state",
                        "retail_price_usd_per_gallon",
                        "route_mile",
                        "distance_from_route_miles",
                        "gallons_purchased",
                        "purchase_cost_usd",
                    ],
                    "properties": {
                        "station_id": {"type": "integer", "minimum": 1},
                        "name": {"type": "string", "minLength": 1},
                        "address": {"type": "string", "minLength": 1},
                        "city": {"type": "string", "minLength": 1},
                        "state": {"type": "string", "pattern": "^[A-Z]{2}$"},
                        "retail_price_usd_per_gallon": {"type": "string"},
                        "route_mile": {"type": "number", "minimum": 0},
                        "distance_from_route_miles": {"type": "number", "minimum": 0},
                        "gallons_purchased": {"type": "number", "exclusiveMinimum": 0},
                        "purchase_cost_usd": {
                            "type": "string",
                            "pattern": r"^\d+\.\d{2}$",
                        },
                    },
                },
            },
        }

    def validate_result_schema(self) -> None:
        """Validate the result owned by this model."""
        validate(self.result, self.result_schema)

    def save(self, *args, **kwargs) -> None:
        """Validate the calculated result before persistence."""
        try:
            self.validate_result_schema()
        except JsonSchemaValidationError as error:
            raise ValidationError({"result": error.message}) from error
        super().save(*args, **kwargs)
