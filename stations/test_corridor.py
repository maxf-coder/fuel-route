from django.test import SimpleTestCase, TestCase

from stations.models import Station
from stations.services.corridor import select_corridor_stations
from stations.services.routing import Route
from stations.services.station_source import (
    StationPoint,
    load_stations,
    reset_station_cache,
)


def _station(lon: float, lat: float, price: float = 3.0, opis_id: str = "1"):
    return StationPoint(
        opis_id=opis_id,
        name="Test Station",
        address="I-10, EXIT 1",
        city="Test",
        state="TX",
        lat=lat,
        lon=lon,
        price=price,
    )


def _route() -> Route:
    return Route(
        distance_miles=60.0,
        duration_seconds=3600,
        coordinates=[(-86.0, 36.0), (-85.0, 36.0)],
    )


class CorridorTests(SimpleTestCase):
    def test_station_near_route_is_included(self):
        result = select_corridor_stations(_route(), [_station(-85.5, 36.01)])

        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0].mile_marker, 30.0, delta=0.5)
        self.assertLess(result[0].distance_to_route_miles, 1.0)

    def test_station_far_from_route_is_excluded(self):
        result = select_corridor_stations(_route(), [_station(-85.5, 36.2)])

        self.assertEqual(result, [])

    def test_start_and_finish_markers(self):
        result = select_corridor_stations(
            _route(),
            [
                _station(-86.0, 36.0, opis_id="start"),
                _station(-85.0, 36.0, opis_id="finish"),
            ],
        )

        self.assertEqual([item.opis_id for item in result], ["start", "finish"])
        self.assertAlmostEqual(result[0].mile_marker, 0.0, delta=0.1)
        self.assertAlmostEqual(result[1].mile_marker, 60.0, delta=0.1)

    def test_same_mile_keeps_lowest_price(self):
        result = select_corridor_stations(
            _route(),
            [
                _station(-85.5, 36.0, price=3.5, opis_id="expensive"),
                _station(-85.5, 36.0, price=2.5, opis_id="cheap"),
            ],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].opis_id, "cheap")

    def test_mile_markers_increase_along_route(self):
        result = select_corridor_stations(
            _route(),
            [
                _station(-85.2, 36.0, opis_id="c"),
                _station(-85.8, 36.0, opis_id="a"),
                _station(-85.5, 36.0, opis_id="b"),
            ],
        )

        self.assertEqual([item.opis_id for item in result], ["a", "b", "c"])
        self.assertLess(result[0].mile_marker, result[1].mile_marker)
        self.assertLess(result[1].mile_marker, result[2].mile_marker)

    def test_empty_route_returns_empty(self):
        route = Route(distance_miles=0, duration_seconds=0, coordinates=[])

        self.assertEqual(select_corridor_stations(route, []), [])


class StationSourceTests(TestCase):
    def setUp(self):
        reset_station_cache()

    def tearDown(self):
        reset_station_cache()

    def test_loads_only_stations_with_coordinates(self):
        Station.objects.create(
            opis_id="1",
            name="With coords",
            address="I-10",
            city="Test",
            state="TX",
            price="3.00",
            lat=30.0,
            lon=-100.0,
        )
        Station.objects.create(
            opis_id="2",
            name="Without coords",
            address="I-10",
            city="Test",
            state="TX",
            price="3.10",
        )

        points = load_stations()

        self.assertEqual([point.opis_id for point in points], ["1"])
        self.assertEqual(points[0].price, 3.0)
