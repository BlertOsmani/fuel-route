"""Framework-independent failures raised by route-planning services."""


class DomainError(Exception):
    """Base exception for expected route-planning failures."""

    message = "The request could not be completed."

    def __init__(self) -> None:
        """Initialize the exception with its public-safe message."""
        super().__init__(self.message)


class LocationNotFound(DomainError):
    """Report a location that the provider could not resolve."""

    message = "A location could not be resolved."


class LocationOutsideUSA(DomainError):
    """Report a resolved endpoint outside the United States."""

    message = "Both locations must be within the USA."


class RouteInfeasible(DomainError):
    """Report that no driving route exists between the endpoints."""

    message = "No driving route exists between the locations."


class FuelPlanInfeasible(DomainError):
    """Report a route gap beyond the vehicle range."""

    message = "The route contains a gap beyond the vehicle's 500-mile range."


class ProviderError(DomainError):
    """Report a failed routing-provider request."""

    message = "The routing provider request failed."
