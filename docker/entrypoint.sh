#!/bin/sh
# Container start-up: wait for the database, migrate, load reference data, then exec the CMD.
# Data loads are idempotent (keyed on file SHA-256), so restarts take ~1 s.
set -eu

if [ "${WAIT_FOR_DB:-1}" = "1" ]; then
    python manage.py wait_for_db --timeout "${DB_WAIT_TIMEOUT:-60}"
fi

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
    python manage.py migrate --noinput
fi

if [ "${LOAD_REFERENCE_DATA:-1}" = "1" ]; then
    python manage.py load_places
    python manage.py load_fuel_stations
fi

exec "$@"
