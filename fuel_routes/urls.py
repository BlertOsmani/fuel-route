"""Router configuration for the fuel-routes application."""

from rest_framework.routers import SimpleRouter

from fuel_routes.views import FuelRoutePlanViewSet

router = SimpleRouter(trailing_slash=False)
router.register("routes/fuel-plan", FuelRoutePlanViewSet)

urlpatterns = router.urls
