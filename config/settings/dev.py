"""Local development Django settings."""

import os

from .base import *  # noqa: F403
from .base import BASE_DIR, DB_ENGINE, env_bool

DEBUG = env_bool("DJANGO_DEBUG", default=True)

if not SECRET_KEY:  # noqa: F405
    # Development-only ephemeral fallback so `check` works before .env is populated.
    SECRET_KEY = "dev-only-insecure-fallback-set-DJANGO_SECRET_KEY-in-env"

if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / os.getenv("SQLITE_NAME", "db.sqlite3"),
        }
    }

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Optional synchronous execution when Redis/Celery worker is not running locally
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_EAGER_PROPAGATES = env_bool("CELERY_TASK_EAGER_PROPAGATES", default=True)

if not env_bool("USE_REDIS_CACHE", default=False):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "facefind-dev-cache",
        }
    }
