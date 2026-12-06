from unittest.mock import patch

from django.test import SimpleTestCase

from stations.services.corridor import CandidateStation
from stations.services.geocoding import Place
from stations.services.planner import FuelPlan
from stations.services.route_planning import build_route_plan
from stations.services.routing import Route


@patch("stations.services.route_planning.plan_fuel")
@patch("stations.services.route_planning.select_corridor_stations")
@patch("stations.services.route_planning.fetch_route")
@patch("stations.services.route_planning.resolve_location")
class RoutePlanningTests(SimpleTestCase):
    def test_wires_services_together(
        self, resolve, fetch, corridor, plan
    ):
        start = Place(input="A", lat=36.0, lon=-86.0, label="A")
        finish = Place(input="B", lat=34.0, lon=-118.0, label="B")
        route = Route(
            distance_miles=600.0,
            duration_seconds=36000.0,
            coordinates=[(-86.0, 36.0), (-118.0, 34.0)],
        )
        candidate = CandidateStation(
            opis_id="1",
            name="Test",
            address="I-10",
            city="Test",
            state="TX",
            lat=30.0,
            lon=-100.0,
            price=3.0,
            mile_marker=300.0,
            distance_to_route_miles=0.5,
        )
        fuel = FuelPlan(True, [], 0.0, 0.0, 60.0)

        resolve.side_effect = [start, finish]
        fetch.return_value = route
        corridor.return_value = [candidate]
        plan.return_value = fuel

        result = build_route_plan("A", "B")

        resolve.assert_any_call("A")
        resolve.assert_any_call("B")
        fetch.assert_called_once_with(start, finish)
        corridor.assert_called_once_with(route)
        plan.assert_called_once_with(600.0, [candidate])
        self.assertIs(result.start, start)
        self.assertIs(result.finish, finish)
        self.assertIs(result.route, route)
        self.assertEqual(result.stations, [candidate])
        self.assertIs(result.fuel, fuel)
