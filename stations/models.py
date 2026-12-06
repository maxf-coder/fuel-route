from django.db import models


class Station(models.Model):
    class GeocodeQuality(models.TextChoices):
        CENSUS_ADDRESS = "census_address", "Census full address"
        PHOTON_ADDRESS = "photon_address", "Photon full address"
        PHOTON_NAME = "photon_name", "Photon name + city/state"
        NOMINATIM_ADDRESS = "nominatim_address", "Nominatim full address"
        NOMINATIM_NAME = "nominatim_name", "Nominatim name + city/state"
        OSM_ADDRESS = "osm_address", "OSM street address"
        OSM_EXIT = "osm_exit", "OSM highway exit"
        OSM_NAME = "osm_name", "OSM station name"
        OSM_BRAND = "osm_brand", "OSM brand near exit/city"
        CITY_CENTROID = "city_centroid", "City centroid"
        STATE_CENTROID = "state_centroid", "State centroid"
        FAILED = "failed", "Failed"

    opis_id = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    price = models.DecimalField(max_digits=9, decimal_places=5)

    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    geocode_quality = models.CharField(
        max_length=32,
        choices=GeocodeQuality.choices,
        blank=True,
    )
    geocoded_at = models.DateTimeField(null=True, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["state", "city", "name"]
        indexes = [
            models.Index(fields=["lat", "lon"], name="station_lat_lon_idx"),
            models.Index(fields=["state", "city"], name="station_state_city_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state})"