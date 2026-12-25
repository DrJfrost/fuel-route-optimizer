"""Test settings: hermetic (no network, no Redis), fast and deterministic."""

from __future__ import annotations

import os

import dj_database_url

from config.settings.base import *  # noqa: F403

# Run against SQLite by default; set TEST_DATABASE_URL (as docker compose does) for Postgres.
DATABASES = {"default": dj_database_url.parse(os.environ.get("TEST_DATABASE_URL", "sqlite://:memory:"))}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "tests"}}

DEBUG = False
SECRET_KEY = "test-secret-key-not-used-in-production"  # noqa: S105
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_CLASSES": []}
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = ["rest_framework.renderers.JSONRenderer"]

# Upstream URLs are fake on purpose: any accidental real request fails loudly.
OSRM_BASE_URLS = ["https://osrm.test", "https://osrm-fallback.test"]
NOMINATIM_BASE_URL = "https://nominatim.test"
GEOCODER_FALLBACK_ENABLED = True
WHITENOISE_USE_FINDERS = True
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
LOGGING = {"version": 1, "disable_existing_loggers": False, "root": {"level": "WARNING"}}
