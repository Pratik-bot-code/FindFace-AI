"""Test suite Django settings."""

import tempfile
from pathlib import Path

from .base import *  # noqa: F403
from .base import env_bool

DEBUG = False
SECRET_KEY = "test-only-secret-key-not-for-production"

if not env_bool("TEST_USE_POSTGRES", default=False):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

_TEST_TMP_DIR = tempfile.mkdtemp(prefix="facefind_test_")
PRIVATE_MEDIA_ROOT = Path(_TEST_TMP_DIR) / "private_media"  # noqa: F405
VECTOR_STORE_ROOT = Path(_TEST_TMP_DIR) / "vector_store"  # noqa: F405

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# Keep Phase 2 upload tests isolated from Phase 3/4 model auto-triggers;
# Phase 3/4 tests explicitly invoke or enable detection/embedding with mocks.
AUTO_DETECT_FACES_ON_UPLOAD = False
AUTO_EMBED_ON_DETECTION = False

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "facefind-test-cache",
    }
}
