"""Application configuration for fuel routes."""

from django.apps import AppConfig


class FuelRoutesConfig(AppConfig):
    """Configure the fuel-routes Django application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "fuel_routes"
