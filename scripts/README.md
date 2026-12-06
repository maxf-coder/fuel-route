# Reference data scripts

These are the one-off scripts that produced the offline reference data used by
`manage.py geocode_stations`. They are kept so the extraction can be audited
and reproduced. The API never runs them.

## Outputs

| File | Script | Rows |
|---|---|---|
| `data/osm/fuel_pois.csv` | `fetch_osm_fuel.py` | 113,549 |
| `data/osm/junctions.csv` | `fetch_osm_junctions.py` | 82,140 |
| `data/us_city_centroids.csv` | `build_city_centroids.py` + `backfill_city_centroids.py` | 3,687 + backfill |
| `data/stations_geocoded.csv` | `manage.py geocode_stations` | 6,626 |

`data/osm/` is gitignored because the raw extracts are large and can be
rebuilt. `data/us_city_centroids.csv` and `data/stations_geocoded.csv` are
committed so the database can be rebuilt without running any of this.

## Sources

- **OpenStreetMap** — fuel stations (`amenity=fuel`) and motorway junctions
  (`highway=motorway_junction`), fetched through the Overpass API.
  © OpenStreetMap contributors, ODbL 1.0.
- **US Census Gazetteer 2023** — incorporated places and county subdivisions.
  Public domain.
  - https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2023_Gazetteer/2023_Gaz_place_national.zip
  - https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2023_Gazetteer/2023_Gaz_cousubs_national.zip
- **GeoNames cities500** — small unincorporated places. CC BY 4.0.
  - https://download.geonames.org/export/dump/cities500.zip
- **ArcGIS World Geocoding Service** — offline fallback for small towns that
  are absent from the Census/GeoNames files. No API key; used only by the
  one-time backfill, and each result is checked against the state bounding box.
  - https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates

## Commands

Run from the repository root:

```bash
# inspect the plan without network access
uv run python scripts/fetch_osm_fuel.py --dry-run
uv run python scripts/fetch_osm_junctions.py --dry-run
uv run python scripts/build_city_centroids.py --dry-run
uv run python scripts/backfill_city_centroids.py --dry-run

# reproduce the reference files
uv run python scripts/fetch_osm_fuel.py
uv run python scripts/fetch_osm_junctions.py
uv run python scripts/build_city_centroids.py
uv run python scripts/backfill_city_centroids.py
```

Each Overpass script caches every state or tile under `data/osm/cache/`, so an
interrupted run can be restarted. `--force` refetches everything.

## Notes

- The Overpass queries are:
  - `nwr["amenity"="fuel"](min_lat,min_lon,max_lat,max_lon); out center tags;`
  - `node["highway"="motorway_junction"](south,west,north,east); out body;`
- The default Overpass mirror is `maps.vk.com`; the public `overpass-api.de`
  instance was unreliable during the original run. Use `--url` to change it.
- The centroid script matches names within the same state and tries several
  spellings, including dropping suffixes such as `City`, `Town` and `CDP`.
- Nominatim is only used with `--nominatim`; it produced no rows in the
  committed file. The Census/GeoNames match leaves a few dozen small
  unincorporated towns unresolved, which `backfill_city_centroids.py` fills
  from ArcGIS. Run the backfill after the centroid build, then re-run
  `manage.py geocode_stations`.
