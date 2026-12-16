"""Input validation and representation for route-plan resources."""

from rest_framework import serializers

from fuel_routes.models import RoutePlan


class RoutePlanSerializer(serializers.ModelSerializer):
    """Validate input and represent persisted route-plan resources."""

    resolved_start = serializers.JSONField(source="result.resolved_start", read_only=True)
    resolved_finish = serializers.JSONField(source="result.resolved_finish", read_only=True)
    route = serializers.JSONField(source="result.route", read_only=True)
    fuel = serializers.JSONField(source="result.fuel", read_only=True)
    stops = serializers.JSONField(source="result.stops", read_only=True)
    map = serializers.JSONField(source="result.map", read_only=True)
    attribution = serializers.CharField(source="result.attribution", read_only=True)

    class Meta:
        """Expose two writable inputs and the calculated result."""

        model = RoutePlan
        fields = (
            "id",
            "start",
            "finish",
            "resolved_start",
            "resolved_finish",
            "route",
            "fuel",
            "stops",
            "map",
            "attribution",
            "created_at",
        )
        read_only_fields = (
            "id",
            "resolved_start",
            "resolved_finish",
            "route",
            "fuel",
            "stops",
            "map",
            "attribution",
            "created_at",
        )

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        """Require distinct start and finish queries."""
        if attrs["start"].casefold() == attrs["finish"].casefold():
            raise serializers.ValidationError("Start and finish must be different.")
        return attrs
