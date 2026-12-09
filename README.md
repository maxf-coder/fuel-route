# Fuel Route Planner

Django REST API + Leaflet map that returns a US driving route and the
cheapest fuel stops for a 500-mile-range, 10 MPG vehicle.

## Run (WSL2 / Linux)

```bash
uv sync
cp .env.example .env          # then set a real DJANGO_SECRET_KEY
uv run python manage.py migrate
uv run python manage.py import_stations
uv run python manage.py runserver 0.0.0.0:8000
```

Open <http://localhost:8000/>.

> **WSL2:** bind to `0.0.0.0`, not the default `127.0.0.1`.
>
> Windows often has a `netsh interface portproxy` rule such as
> `0.0.0.0:8000 -> <wsl-ip>:8000`. That proxy can only reach the WSL
> guest over its network IP, so a server bound to `127.0.0.1` is
> unreachable from the Windows browser and shows `ERR_CONNECTION_RESET`.
> `runserver 0.0.0.0:8000` fixes it.

If you need direct access over the WSL IP, also allow it in `.env`:

```env
DJANGO_ALLOWED_HOSTS=*
```

## Docker

```bash
docker compose up --build
```

Open <http://localhost:8000/>.

The container runs migrations and imports the committed station CSV on
start (`import_stations` is an idempotent upsert), then serves on
`0.0.0.0:8000`. SQLite lives inside the container, so `docker compose down`
discards it; the next start re-imports in a couple of seconds.

Override `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, and `DJANGO_ALLOWED_HOSTS`
for anything beyond a local demo.

### Production upgrade

The Docker setup is a demo (Django `runserver`, SQLite). For production:

- Use **PostgreSQL + PostGIS**: store stations as a `PointField`, add a
  GiST index, and filter the route corridor with `ST_DWithin` instead of
  the in-memory grid.
- Run **gunicorn** behind nginx and serve static assets with WhiteNoise.
- Keep `data/stations_geocoded.csv` as the offline seed; no CSV is read
  at request time.

## API

`POST /api/route/`

```json
{ "start": "Nashville, TN", "finish": "34.05,-118.24" }
```

`start` / `finish` accept free text or `"lat,lon"`. The response contains
the route GeoJSON, fuel stops, total gallons (`distance / 10`), gallons
purchased, and total fuel cost.

```bash
curl -s -X POST http://localhost:8000/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Nashville, TN","finish":"Los Angeles, CA"}'
```

## Tests

```bash
uv run python manage.py test
```

## Postman

Import both files into Postman:

- `postman/fuel-route.postman_collection.json`
- `postman/local.postman_environment.json`

Select the **Fuel Route - Local** environment, then use **Run collection**.
Every request asserts its status code and response shape.

| Request | Expected |
|---|---|
| Long route — Nashville → Los Angeles | `200`, 11 stops, ~$446.74 |
| Reverse route — Los Angeles → Nashville | `200`, 12 stops |
| Coordinates only | `200`, exact lat/lon, 11 stops |
| Street addresses — NYC → DC | `200`, 0 stops, `$0` |
| Short trip — Miami → Orlando | `200`, 0 stops, `$0` |
| Just over one tank — Austin → New Orleans | `200`, 1 stop |
| Invalid coordinates — `999,999` | `400` |
| Ungeocodable place — `abc,def` | `400` |
| Missing field | `400` |
| No feasible plan — Seattle → San Diego | `422` |

Headless run with Newman:

```bash
npx newman run postman/fuel-route.postman_collection.json \
  -e postman/local.postman_environment.json
```

Expected: **10 requests, 29 assertions, 0 failures**.

## Data coverage caveat

The source OPIS file is uneven across states: California has only
**16 raw rows** (**8 stations** after dedupe and geocoding), Oregon 29, and
Washington 52. Long West Coast routes can therefore return `422`
("No fuel station within 490 miles") even though the planner is working
correctly. Use Texas, Midwest, South, or East Coast routes for the demo;
the map page default (Nashville → Los Angeles) works because it only
needs coverage until the final miles.

## Data

The station list is built offline from the OPIS CSV plus OSM and Census
data; see [`scripts/README.md`](scripts/README.md) for sources, licenses,
and reproduction steps. Request-time services are Photon (geocoding, with
an automatic Nominatim fallback) and OSRM (routing); Leaflet is served
locally.

## Basemap

The map uses **Esri World Street Map** tiles (`server.arcgisonline.com`)
with a one-time fallback to **USGS The National Map** topo tiles. Both are
keyless. OpenStreetMap's volunteer servers are intentionally not used:
they return a "policy blocked" image for anonymous/localhost clients, and
CARTO's keyless raster tiles now return an "API KEY REQUIRED" watermark.

Tile attribution is rendered in the map corner and must stay in place:

- Tiles © Esri — Source: Esri, HERE, Garmin, OpenStreetMap contributors
- Fallback tiles © USGS The National Map
