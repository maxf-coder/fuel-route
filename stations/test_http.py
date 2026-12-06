from unittest.mock import Mock

import requests
from django.test import SimpleTestCase, override_settings

from stations.services.http import (
    UpstreamClientError,
    UpstreamServerError,
    get_json,
)


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@override_settings(
    HTTP_USER_AGENT='test-agent',
    HTTP_TIMEOUT_CONNECT=1,
    HTTP_TIMEOUT_READ=1,
)
class HttpTests(SimpleTestCase):
    def test_success_returns_json(self):
        session = Mock()
        session.get.return_value = FakeResponse(200, {'ok': True})

        self.assertEqual(
            get_json('https://example.test', session=session), {'ok': True}
        )
        self.assertEqual(session.get.call_count, 1)

    def test_4xx_is_not_retried(self):
        session = Mock()
        session.get.return_value = FakeResponse(400)

        with self.assertRaises(UpstreamClientError):
            get_json('https://example.test', session=session)
        self.assertEqual(session.get.call_count, 1)

    def test_5xx_raises_server_error(self):
        session = Mock()
        session.get.return_value = FakeResponse(500)

        with self.assertRaises(UpstreamServerError):
            get_json('https://example.test', session=session, attempts=1)
        self.assertEqual(session.get.call_count, 1)

    def test_network_error_raises_server_error(self):
        session = Mock()
        session.get.side_effect = requests.ConnectionError('no network')

        with self.assertRaises(UpstreamServerError):
            get_json('https://example.test', session=session, attempts=1)
        self.assertEqual(session.get.call_count, 1)
