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

## Data

The station list is built offline from the OPIS CSV plus OSM and Census
data; see [`scripts/README.md`](scripts/README.md) for sources, licenses,
and reproduction steps. Request-time services are Photon (geocoding) and
OSRM (routing); Leaflet is served locally.

## Basemap

The map uses **Esri World Street Map** tiles (`server.arcgisonline.com`)
with a one-time fallback to **USGS The National Map** topo tiles. Both are
keyless. OpenStreetMap's volunteer servers are intentionally not used:
they return a "policy blocked" image for anonymous/localhost clients, and
CARTO's keyless raster tiles now return an "API KEY REQUIRED" watermark.

Tile attribution is rendered in the map corner and must stay in place:

- Tiles © Esri — Source: Esri, HERE, Garmin, OpenStreetMap contributors
- Fallback tiles © USGS The National Map
