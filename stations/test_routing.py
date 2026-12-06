from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from stations.services.geocoding import Place
from stations.services.http import UpstreamClientError, UpstreamServerError
from stations.services.routing import (
    RoutingError,
    RoutingServiceError,
    fetch_route,
)

START = Place(input='start', lat=36.0, lon=-86.0)
FINISH = Place(input='finish', lat=34.0, lon=-118.0)


@override_settings(OSRM_BASE_URL='https://osrm.test')
class RoutingTests(SimpleTestCase):
    @patch('stations.services.routing.get_json')
    def test_route_is_parsed(self, get_json):
        get_json.return_value = {
            'code': 'Ok',
            'routes': [
                {
                    'distance': 160934.4,
                    'duration': 7200,
                    'geometry': {
                        'coordinates': [[-86.0, 36.0], [-118.0, 34.0]]
                    },
                }
            ],
        }

        route = fetch_route(START, FINISH)

        self.assertAlmostEqual(route.distance_miles, 100.0)
        self.assertEqual(route.duration_seconds, 7200)
        self.assertEqual(route.coordinates[0], (-86.0, 36.0))
        self.assertEqual(route.coordinates[-1], (-118.0, 34.0))

    @patch('stations.services.routing.get_json')
    def test_no_route_is_rejected(self, get_json):
        get_json.return_value = {'code': 'NoRoute', 'message': 'no route'}

        with self.assertRaises(RoutingError):
            fetch_route(START, FINISH)

    @patch('stations.services.routing.get_json')
    def test_empty_routes_are_rejected(self, get_json):
        get_json.return_value = {'code': 'Ok', 'routes': []}

        with self.assertRaises(RoutingError):
            fetch_route(START, FINISH)

    @patch('stations.services.routing.get_json')
    def test_zero_distance_is_rejected(self, get_json):
        get_json.return_value = {
            'code': 'Ok',
            'routes': [
                {
                    'distance': 0,
                    'duration': 0,
                    'geometry': {
                        'coordinates': [[-86.0, 36.0], [-86.0, 36.0]]
                    },
                }
            ],
        }

        with self.assertRaises(RoutingError):
            fetch_route(START, FINISH)

    @patch('stations.services.routing.get_json')
    def test_invalid_geometry_is_rejected(self, get_json):
        get_json.return_value = {
            'code': 'Ok',
            'routes': [
                {
                    'distance': 1000,
                    'duration': 10,
                    'geometry': {'coordinates': []},
                }
            ],
        }

        with self.assertRaises(RoutingServiceError):
            fetch_route(START, FINISH)

    @patch(
        'stations.services.routing.get_json',
        side_effect=UpstreamServerError('down'),
    )
    def test_service_error(self, _get_json):
        with self.assertRaises(RoutingServiceError):
            fetch_route(START, FINISH)

    @patch(
        'stations.services.routing.get_json',
        side_effect=UpstreamClientError('bad request'),
    )
    def test_client_error(self, _get_json):
        with self.assertRaises(RoutingError):
            fetch_route(START, FINISH)
