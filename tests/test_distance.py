import math

import pytest

from services.distance import estimate_walking_minutes, haversine_distance


def test_same_coordinates_have_zero_distance() -> None:
    assert haversine_distance(25.017, 121.539, 25.017, 121.539) == 0


def test_known_one_degree_equatorial_distance() -> None:
    distance = haversine_distance(0, 0, 0, 1)

    assert distance == pytest.approx(111_194.9266, abs=0.001)


def test_distance_is_symmetric() -> None:
    forward = haversine_distance(25.017, 121.539, 25.02, 121.545)
    reverse = haversine_distance(25.02, 121.545, 25.017, 121.539)

    assert forward == pytest.approx(reverse, rel=1e-12)


def test_750_meters_is_ten_walking_minutes() -> None:
    assert estimate_walking_minutes(750) == 10


@pytest.mark.parametrize(
    ("coordinates", "message"),
    [
        ((91, 0, 0, 0), "latitude"),
        ((0, -181, 0, 0), "longitude"),
        ((0, 0, math.nan, 0), "latitude"),
        ((0, 0, 0, math.inf), "longitude"),
    ],
)
def test_haversine_rejects_invalid_coordinates(
    coordinates: tuple[float, float, float, float],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        haversine_distance(*coordinates)


@pytest.mark.parametrize("distance", [-1, math.nan, math.inf])
def test_walking_estimate_rejects_invalid_distances(distance: float) -> None:
    with pytest.raises(ValueError, match="distance_meters"):
        estimate_walking_minutes(distance)


def test_haversine_handles_antipodal_floating_point_edge() -> None:
    distance = haversine_distance(45, 0, -45, 180)

    assert math.isfinite(distance)
    assert distance == pytest.approx(math.pi * 6_371_000)
