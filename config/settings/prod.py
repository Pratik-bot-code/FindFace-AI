"""Production Django settings."""

import os
import sys

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key

from .base import *  # noqa: F403
from .base import BASE_DIR, DATABASES, env_bool, env_list

DEBUG = False

_is_collectstatic = any(arg == "collectstatic" for arg in sys.argv)

if not SECRET_KEY or len(SECRET_KEY) < 32:  # noqa: F405
    if _is_collectstatic:
        # Allow `manage.py collectstatic` during container/Vercel build before runtime
        # secrets are injected; runtime WSGI/ASGI still strictly requires DJANGO_SECRET_KEY.
        SECRET_KEY = get_random_secret_key()
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY (or SECRET_KEY) must be set to a secure random string "
            "(>= 32 chars) in production."
        )

if DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
    raise ImproperlyConfigured("Production requires PostgreSQL database configuration.")

CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
_vercel_url = os.getenv("VERCEL_URL", "").strip()
if _vercel_url:
    _vercel_origin = f"https://{_vercel_url}"
    if _vercel_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_vercel_origin)
if (
    os.getenv("VERCEL") in {"1", "true", "True"}
    and "https://*.vercel.app" not in CSRF_TRUSTED_ORIGINS
):
    CSRF_TRUSTED_ORIGINS.append("https://*.vercel.app")

if not os.getenv("REDIS_CACHE_URL", "").strip():
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "facefind-prod-fallback-cache",
        }
    }

SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", default=True)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
