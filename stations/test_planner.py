from django.test import SimpleTestCase

from stations.services.corridor import CandidateStation
from stations.services.planner import plan_fuel


def _station(mile: float, price: float, opis_id: str | None = None):
    return CandidateStation(
        opis_id=opis_id or f"s{mile:g}",
        name="Test Station",
        address="I-10, EXIT 1",
        city="Test",
        state="TX",
        lat=0.0,
        lon=0.0,
        price=price,
        mile_marker=float(mile),
        distance_to_route_miles=0.0,
    )


class FuelPlannerTests(SimpleTestCase):
    def test_short_trip_needs_no_fuel(self):
        plan = plan_fuel(300, [_station(100, 3.0)])

        self.assertTrue(plan.feasible)
        self.assertEqual(plan.stops, [])
        self.assertEqual(plan.total_cost, 0.0)
        self.assertEqual(plan.total_gallons_purchased, 0.0)
        self.assertAlmostEqual(plan.total_gallons, 30.0)

    def test_exactly_one_tank_needs_no_fuel(self):
        plan = plan_fuel(490, [])

        self.assertTrue(plan.feasible)
        self.assertEqual(plan.stops, [])
        self.assertEqual(plan.total_cost, 0.0)

    def test_single_stop_reaches_finish(self):
        plan = plan_fuel(600, [_station(300, 3.0)])

        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.stops), 1)
        stop = plan.stops[0]
        self.assertEqual(stop.mile_marker, 300.0)
        self.assertAlmostEqual(stop.gallons, 11.0)
        self.assertAlmostEqual(stop.cost, 33.0)
        self.assertAlmostEqual(plan.total_cost, 33.0)
        self.assertAlmostEqual(plan.total_gallons_purchased, 11.0)
        self.assertAlmostEqual(plan.total_gallons, 60.0)

    def test_prefers_cheaper_station_within_range(self):
        plan = plan_fuel(
            900,
            [_station(400, 3.5, "expensive"), _station(450, 2.5, "cheap")],
        )

        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.stops), 1)
        self.assertEqual(plan.stops[0].opis_id, "cheap")
        self.assertAlmostEqual(plan.stops[0].gallons, 41.0)
        self.assertAlmostEqual(plan.total_cost, 102.5)
        self.assertAlmostEqual(plan.total_gallons, 90.0)

    def test_fills_tank_when_no_cheaper_station(self):
        plan = plan_fuel(
            1200,
            [
                _station(300, 2.0),
                _station(600, 3.0),
                _station(900, 2.5),
            ],
        )

        self.assertTrue(plan.feasible)
        self.assertEqual(
            [stop.mile_marker for stop in plan.stops], [300.0, 600.0, 900.0]
        )
        self.assertAlmostEqual(plan.stops[0].gallons, 30.0)
        self.assertAlmostEqual(plan.stops[1].gallons, 11.0)
        self.assertAlmostEqual(plan.stops[2].gallons, 30.0)
        self.assertAlmostEqual(plan.total_gallons_purchased, 71.0)
        self.assertAlmostEqual(plan.total_cost, 168.0)
        self.assertAlmostEqual(plan.total_gallons, 120.0)

    def test_infeasible_gap(self):
        plan = plan_fuel(
            1200,
            [_station(300, 2.0), _station(900, 2.5)],
        )

        self.assertFalse(plan.feasible)
        self.assertEqual(plan.stops, [])
        self.assertIn("No fuel station", plan.reason)

    def test_buys_partial_tank_to_reach_cheaper_station(self):
        plan = plan_fuel(
            800,
            [_station(400, 3.0, "A"), _station(700, 2.0, "B")],
        )

        self.assertTrue(plan.feasible)
        self.assertEqual([stop.opis_id for stop in plan.stops], ["A", "B"])
        self.assertAlmostEqual(plan.stops[0].gallons, 21.0)
        self.assertAlmostEqual(plan.stops[1].gallons, 10.0)
        self.assertAlmostEqual(plan.total_cost, 83.0)
        self.assertAlmostEqual(plan.total_gallons_purchased, 31.0)

    def test_stations_outside_route_are_ignored(self):
        plan = plan_fuel(
            600,
            [
                _station(0, 1.0, "before"),
                _station(600, 1.0, "after"),
                _station(300, 3.0, "middle"),
            ],
        )

        self.assertTrue(plan.feasible)
        self.assertEqual([stop.opis_id for stop in plan.stops], ["middle"])
        self.assertAlmostEqual(plan.total_cost, 33.0)

    def test_input_order_does_not_matter(self):
        stations = [
            _station(900, 2.5),
            _station(300, 2.0),
            _station(600, 3.0),
        ]

        plan = plan_fuel(1200, stations)

        self.assertEqual(
            [stop.mile_marker for stop in plan.stops], [300.0, 600.0, 900.0]
        )

    def test_zero_distance(self):
        plan = plan_fuel(0, [])

        self.assertTrue(plan.feasible)
        self.assertEqual(plan.stops, [])
        self.assertEqual(plan.total_cost, 0.0)
        self.assertEqual(plan.total_gallons, 0.0)
