#!/bin/sh
set -eu

# Boot the demo: create the schema, load the committed station CSV, then serve.
# import_stations is an idempotent upsert, so restarts are safe.
python manage.py migrate --noinput
python manage.py import_stations

exec python manage.py runserver 0.0.0.0:8000 --noreload
