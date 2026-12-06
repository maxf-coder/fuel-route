from unittest.mock import patch

from rest_framework.test import APISimpleTestCase

from stations.services.corridor import CandidateStation
from stations.services.geocoding import (
    GeocodingError,
    GeocodingServiceError,
    Place,
)
from stations.services.planner import FuelPlan, FuelStop
from stations.services.route_planning import RoutePlan
from stations.services.routing import (
    Route,
    RoutingError,
    RoutingServiceError,
)


def _candidate() -> CandidateStation:
    return CandidateStation(
        opis_id="1",
        name="Test Station",
        address="I-10, EXIT 1",
        city="Test",
        state="TX",
        lat=30.0,
        lon=-100.0,
        price=3.0,
        mile_marker=300.0,
        distance_to_route_miles=0.5,
    )


def _route_plan(feasible: bool = True) -> RoutePlan:
    start = Place(input="A", lat=36.0, lon=-86.0, label="A, USA")
    finish = Place(input="B", lat=34.0, lon=-118.0, label="B, USA")
    route = Route(
        distance_miles=600.0,
        duration_seconds=36000.0,
        coordinates=[(-86.0, 36.0), (-118.0, 34.0)],
    )
    if feasible:
        fuel = FuelPlan(
            feasible=True,
            stops=[
                FuelStop(
                    opis_id="1",
                    name="Test Station",
                    address="I-10, EXIT 1",
                    city="Test",
                    state="TX",
                    lat=30.0,
                    lon=-100.0,
                    price=3.0,
                    mile_marker=300.0,
                    gallons=11.0,
                    cost=33.0,
                )
            ],
            total_cost=33.0,
            total_gallons_purchased=11.0,
            total_gallons=60.0,
        )
    else:
        fuel = FuelPlan(
            feasible=False,
            stops=[],
            total_cost=0.0,
            total_gallons_purchased=0.0,
            total_gallons=60.0,
            reason="No fuel station within 490 miles after mile 300.",
        )
    return RoutePlan(
        start=start,
        finish=finish,
        route=route,
        stations=[_candidate()],
        fuel=fuel,
    )


@patch("stations.views.build_route_plan")
class RouteAPITests(APISimpleTestCase):
    url = "/api/route/"

    def post(self, payload):
        return self.client.post(self.url, payload, format="json")

    def test_success_response(self, build):
        build.return_value = _route_plan()

        response = self.post(
            {"start": "Nashville, TN", "finish": "Los Angeles, CA"}
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["start"]["label"], "A, USA")
        self.assertEqual(body["distance_miles"], 600.0)
        self.assertEqual(body["duration_seconds"], 36000)
        self.assertEqual(body["route"]["type"], "Feature")
        self.assertEqual(body["route"]["geometry"]["type"], "LineString")
        self.assertEqual(len(body["route"]["geometry"]["coordinates"]), 2)
        self.assertEqual(len(body["fuel_stops"]), 1)
        self.assertEqual(body["fuel_stops"][0]["gallons"], 11.0)
        self.assertEqual(body["fuel_stops"][0]["cost"], 33.0)
        self.assertEqual(body["total_cost"], 33.0)
        self.assertEqual(body["total_gallons"], 60.0)
        self.assertEqual(body["total_gallons_purchased"], 11.0)
        self.assertTrue(body["feasible"])
        build.assert_called_once_with("Nashville, TN", "Los Angeles, CA")

    def test_missing_finish_is_400(self, build):
        response = self.post({"start": "Nashville, TN"})

        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_blank_start_is_400(self, build):
        response = self.post({"start": "  ", "finish": "Los Angeles, CA"})

        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_ungeocodable_input_is_400(self, build):
        build.side_effect = GeocodingError("Could not geocode input.")

        response = self.post({"start": "X", "finish": "Y"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("geocode", response.json()["detail"])

    def test_geocoding_outage_is_502(self, build):
        build.side_effect = GeocodingServiceError(
            "Geocoding service is unavailable."
        )

        response = self.post({"start": "X", "finish": "Y"})

        self.assertEqual(response.status_code, 502)

    def test_routing_failure_is_422(self, build):
        build.side_effect = RoutingError("No driving route found.")

        response = self.post({"start": "X", "finish": "Y"})

        self.assertEqual(response.status_code, 422)

    def test_routing_outage_is_502(self, build):
        build.side_effect = RoutingServiceError(
            "Routing service is unavailable."
        )

        response = self.post({"start": "X", "finish": "Y"})

        self.assertEqual(response.status_code, 502)

    def test_infeasible_fuel_plan_is_422(self, build):
        build.return_value = _route_plan(feasible=False)

        response = self.post({"start": "X", "finish": "Y"})

        self.assertEqual(response.status_code, 422)
        self.assertIn("No fuel station", response.json()["detail"])
