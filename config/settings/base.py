"""Django settings, configured from environment variables (see ``.env.example``)."""

from __future__ import annotations

from pathlib import Path

import dj_database_url

from config.env import env_bool, env_float, env_int, env_list, env_str, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")

# --- Core -------------------------------------------------------------------------------------
DEBUG = env_bool("DJANGO_DEBUG", default=False)
# The fallback is deliberately marked insecure so `manage.py check --deploy` flags it.
SECRET_KEY = env_str("DJANGO_SECRET_KEY", "django-insecure-local-development-key-change-me")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1", "0.0.0.0", "[::1]"])  # noqa: S104
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.common",
    "apps.places",
    "apps.stations",
    "apps.routing",
]

MIDDLEWARE = [
    # Route plans carry ~75 kB of geometry; gzip shrinks them ~3x. Responses hold no secrets
    # or CSRF tokens, so compression is not a BREACH risk here.
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Data stores ------------------------------------------------------------------------------
DATABASES = {
    "default": dj_database_url.parse(
        env_str("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
        conn_health_checks=True,
    )
}

REDIS_URL = env_str("REDIS_URL")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "fro",
            "TIMEOUT": 60 * 60 * 24,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "fuel-route-optimizer",
            "KEY_PREFIX": "fro",
            "TIMEOUT": 60 * 60 * 24,
            "OPTIONS": {"MAX_ENTRIES": 2000},
        }
    }

# --- I18N / static ----------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
WHITENOISE_USE_FINDERS = env_bool("WHITENOISE_USE_FINDERS", default=True)
if WHITENOISE_USE_FINDERS:
    # Serve straight from app directories (no collectstatic needed for local runs).
    STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}

# --- Security ---------------------------------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_HTTPONLY = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if env_bool("DJANGO_BEHIND_TLS_PROXY") else None
# Production behind HTTPS: DJANGO_HTTPS=1 turns on redirects, secure cookies and HSTS.
if env_bool("DJANGO_HTTPS"):
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 60 * 60 * 24 * 30)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# The JSON API needs no CSP; the HTML map page enforces a strict nonce-based policy via
# @csp_override (apps/routing/views.py). The middleware emits it only where configured.
SECURE_CSP: dict[str, list[str]] = {}

# --- Django REST framework / OpenAPI ----------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": env_str("API_THROTTLE_RATE", "120/min")},
    # Throttle on the real client address. With 0, X-Forwarded-For (client-controlled) is
    # ignored; set to the number of trusted reverse proxies when deployed behind them.
    "NUM_PROXIES": env_int("NUM_PROXIES", 0),
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Money/gallons are rendered as JSON numbers; keep the OpenAPI schema saying the same.
    "COERCE_DECIMAL_TO_STRING": False,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Optimizer API",
    "DESCRIPTION": (
        "Plans the cheapest fuel stops for a road trip between two US locations. "
        "Vehicle: 500-mile range, 10 mpg. Fuel prices come from the provided OPIS truck-stop file."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# --- Application settings ---------------------------------------------------------------------
VEHICLE_RANGE_MILES = env_float("VEHICLE_RANGE_MILES", 500.0)
VEHICLE_MPG = env_float("VEHICLE_MPG", 10.0)
DEFAULT_STOP_PENALTY_USD = env_float("DEFAULT_STOP_PENALTY_USD", 10.0)
DEFAULT_CORRIDOR_MILES = env_float("DEFAULT_CORRIDOR_MILES", 5.0)
# Start and finish are in the USA, so fuel stops are too unless explicitly allowed.
ALLOW_CANADIAN_STATIONS = env_bool("ALLOW_CANADIAN_STATIONS", default=False)
ROUTE_SIMPLIFY_TOLERANCE_M = env_float("ROUTE_SIMPLIFY_TOLERANCE_M", 50.0)

# Public OSRM servers (no API key). The second is only tried if the first fails.
OSRM_BASE_URLS = env_list(
    "OSRM_BASE_URLS",
    ["https://router.project-osrm.org", "https://routing.openstreetmap.de/routed-car"],
)
NOMINATIM_BASE_URL = env_str("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org")
GEOCODER_FALLBACK_ENABLED = env_bool("GEOCODER_FALLBACK_ENABLED", default=True)
HTTP_USER_AGENT = env_str("HTTP_USER_AGENT", "fuel-route-optimizer/1.0 (Django demo; OSRM + Nominatim client)")
HTTP_TIMEOUT_SECONDS = env_float("HTTP_TIMEOUT_SECONDS", 10.0)

ROUTE_CACHE_TTL_SECONDS = env_int("ROUTE_CACHE_TTL_SECONDS", 60 * 60 * 24)
GEOCODE_CACHE_TTL_SECONDS = env_int("GEOCODE_CACHE_TTL_SECONDS", 60 * 60 * 24 * 30)

DATA_DIR = BASE_DIR / "data"
FUEL_PRICES_CSV = Path(env_str("FUEL_PRICES_CSV", str(DATA_DIR / "fuel-prices-for-be-assessment.csv")))
PLACES_CSV = Path(env_str("PLACES_CSV", str(DATA_DIR / "places.csv.gz")))

# --- Logging ----------------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env_str("LOG_LEVEL", "INFO").upper()},
    "loggers": {"httpx": {"level": "WARNING"}, "httpcore": {"level": "WARNING"}},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
