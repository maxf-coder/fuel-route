from django.test import SimpleTestCase


class MapPageTests(SimpleTestCase):
    def test_map_page_renders(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('id="map"', body)
        self.assertIn('id="start"', body)
        self.assertIn('id="finish"', body)
        self.assertIn("/static/stations/map.js", body)
        self.assertIn("/static/stations/vendor/leaflet/leaflet.js", body)

    def test_map_page_references_frontend_script(self):
        response = self.client.get("/")

        self.assertContains(response, "/static/stations/map.js")

    def test_frontend_calls_route_api(self):
        script = self._frontend_script()

        self.assertIn("/api/route/", script)

    def test_frontend_avoids_openstreetmap_tile_servers(self):
        script = self._frontend_script()

        self.assertNotIn("tile.openstreetmap.org", script)
        self.assertNotIn("cartocdn.com", script)
        self.assertIn("arcgisonline.com", script)

    @staticmethod
    def _frontend_script():
        from django.conf import settings

        return (
            settings.BASE_DIR / "stations" / "static" / "stations" / "map.js"
        ).read_text()

    def test_health_endpoint(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_health_endpoint_with_slash(self):
        response = self.client.get("/health/")

        self.assertEqual(response.status_code, 200)
