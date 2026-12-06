from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from stations.services.geocoding import (
    GeocodingError,
    GeocodingServiceError,
    Place,
    parse_coordinates,
    resolve_location,
)
from stations.services.http import UpstreamServerError


@override_settings(
    PHOTON_URL='https://photon.test/api/',
    GEOCODE_CACHE_SECONDS=60,
)
class GeocodingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_parse_coordinates(self):
        self.assertEqual(
            parse_coordinates('36.1627,-86.7816'), (36.1627, -86.7816)
        )
        self.assertEqual(
            parse_coordinates(' 36.1627 , -86.7816 '), (36.1627, -86.7816)
        )
        self.assertIsNone(parse_coordinates('Nashville, TN'))

    @patch('stations.services.geocoding.get_json')
    def test_coordinate_input_skips_http(self, get_json):
        place = resolve_location('36.1627,-86.7816')

        self.assertIsInstance(place, Place)
        self.assertAlmostEqual(place.lat, 36.1627)
        self.assertAlmostEqual(place.lon, -86.7816)
        get_json.assert_not_called()

    def test_coordinate_outside_usa_is_rejected(self):
        with self.assertRaises(GeocodingError):
            resolve_location('51.5074,-0.1278')

    @patch('stations.services.geocoding.get_json')
    def test_photon_result_is_cached(self, get_json):
        get_json.return_value = {
            'features': [
                {
                    'properties': {
                        'countrycode': 'US',
                        'name': 'Nashville',
                        'city': 'Nashville',
                        'state': 'Tennessee',
                        'country': 'United States',
                    },
                    'geometry': {'coordinates': [-86.779, 36.166]},
                }
            ]
        }

        first = resolve_location('Nashville, TN')
        second = resolve_location('Nashville, TN')

        self.assertEqual(get_json.call_count, 1)
        self.assertEqual(first.lat, second.lat)
        self.assertEqual(first.lon, second.lon)
        self.assertEqual(first.label, 'Nashville, Tennessee, United States')

    @patch('stations.services.geocoding.get_json')
    def test_non_us_result_is_rejected(self, get_json):
        get_json.return_value = {
            'features': [
                {
                    'properties': {'countrycode': 'FR'},
                    'geometry': {'coordinates': [2.35, 48.85]},
                }
            ]
        }

        with self.assertRaises(GeocodingError):
            resolve_location('Paris')

    @patch(
        'stations.services.geocoding.get_json',
        side_effect=UpstreamServerError('down'),
    )
    def test_service_error(self, _get_json):
        with self.assertRaises(GeocodingServiceError):
            resolve_location('Nashville, TN')
