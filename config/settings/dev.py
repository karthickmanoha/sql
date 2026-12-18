"""Development Django settings for SQL Arena."""
import os

from .base import *  # noqa: F403, F401
from .base import BASE_DIR, build_database_config

DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in {"1", "true", "yes"}

if not SECRET_KEY:
    SECRET_KEY = "dev-only-insecure-secret-key-do-not-use-in-production"

if os.environ.get("DATABASE_URL"):
    DATABASES = {"default": build_database_config()}
else:
    # Local fallback strictly for offline Django test/check bootstrapping when PostgreSQL
    # has not been configured in .env yet. Production strictly requires PostgreSQL.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

STORAGES["staticfiles"] = {
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
}

# Django's runserver serves static files directly in dev; omit WhiteNoise to avoid
# missing-staticfiles-directory warnings before collectstatic is run.
MIDDLEWARE = [
    m for m in MIDDLEWARE if m != "whitenoise.middleware.WhiteNoiseMiddleware"
]
