import math
from typing import Literal

Coordinate = tuple[float, float]
DistanceMethod = Literal["haversine", "walking_network"]

EARTH_RADIUS_METERS = 6_371_000
WALKING_SPEED_METERS_PER_MINUTE = 75


def _validate_coordinates(latitude: float, longitude: float) -> None:
    if not math.isfinite(latitude) or not -90 <= latitude <= 90:
        raise ValueError("latitude must be a finite value between -90 and 90")
    if not math.isfinite(longitude) or not -180 <= longitude <= 180:
        raise ValueError("longitude must be a finite value between -180 and 180")


def haversine_distance(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Return great-circle distance in meters between two coordinates."""
    _validate_coordinates(lat1, lon1)
    _validate_coordinates(lat2, lon2)

    latitude_1 = math.radians(lat1)
    latitude_2 = math.radians(lat2)
    delta_latitude = math.radians(lat2 - lat1)
    delta_longitude = math.radians(lon2 - lon1)

    haversine = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(latitude_1)
        * math.cos(latitude_2)
        * math.sin(delta_longitude / 2) ** 2
    )
    haversine = min(1.0, max(0.0, haversine))
    return 2 * EARTH_RADIUS_METERS * math.asin(math.sqrt(haversine))


def estimate_walking_minutes(distance_meters: float) -> float:
    """Estimate walking time at 75 meters per minute."""
    if not math.isfinite(distance_meters) or distance_meters < 0:
        raise ValueError("distance_meters must be a finite non-negative value")
    return distance_meters / WALKING_SPEED_METERS_PER_MINUTE
