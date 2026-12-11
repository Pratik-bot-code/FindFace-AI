"""Base Django settings for FaceFind AI."""

import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    """Parse boolean environment variables safely."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: list[str] | None = None) -> list[str]:
    """Parse comma-separated environment variables into a list."""
    raw = os.getenv(name)
    if not raw:
        return default or []
    return [item.strip() for item in raw.split(",") if item.strip()]


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or os.getenv("SECRET_KEY", "")
DEBUG = env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

_vercel_url = os.getenv("VERCEL_URL", "").strip()
if os.getenv("VERCEL") in {"1", "true", "True"} or _vercel_url:
    if ".vercel.app" not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(".vercel.app")
    if _vercel_url and _vercel_url not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_vercel_url)

PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    or (f"https://{_vercel_url}" if _vercel_url else "")
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Local FaceFind AI apps
    "apps.core.apps.CoreConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.events.apps.EventsConfig",
    "apps.photos.apps.PhotosConfig",
    "apps.detection.apps.DetectionConfig",
    "apps.indexing.apps.IndexingConfig",
    "apps.search.apps.SearchConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.layout_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Custom User Model (defined in Phase 1 before initial migrations)
AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "events:list"
LOGOUT_REDIRECT_URL = "core:home"

# Database: PostgreSQL by default (supports DATABASE_URL or DB_* env vars)
DB_ENGINE = os.getenv("DB_ENGINE", "postgresql").strip().lower()
_database_url = os.getenv("DATABASE_URL", "").strip()
if _database_url.startswith(("postgres://", "postgresql://")):
    DB_ENGINE = "postgresql"
    _parsed_db = urlparse(_database_url)
    _query_opts = parse_qs(_parsed_db.query)
    _db_options = {}
    if "sslmode" in _query_opts and _query_opts["sslmode"]:
        _db_options["sslmode"] = _query_opts["sslmode"][0]
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(_parsed_db.path.lstrip("/")),
            "USER": unquote(_parsed_db.username or ""),
            "PASSWORD": unquote(_parsed_db.password or ""),
            "HOST": _parsed_db.hostname or "127.0.0.1",
            "PORT": str(_parsed_db.port or 5432),
            "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
            "OPTIONS": _db_options,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME", "facefind_db"),
            "USER": os.getenv("DB_USER", "facefind_user"),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "5432"),
            "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Public UI Static Files (CSS/JS/Bootstrap assets only - NEVER event photographs)
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Deployment role: "all" (local), "web" (Vercel), "worker" (AI Celery worker)
_default_role = "web" if os.getenv("VERCEL") in {"1", "true", "True"} else "all"
DEPLOYMENT_ROLE = os.getenv("DEPLOYMENT_ROLE", _default_role).strip().lower()
AI_WORKER_HEALTH_URL = os.getenv("AI_WORKER_HEALTH_URL", "").strip()
AI_WORKER_SHARED_SECRET = os.getenv("AI_WORKER_SHARED_SECRET", "").strip()

# Private Storage & Vector Store Paths (isolated from public URLs)
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local").strip().lower()
PRIVATE_MEDIA_ROOT = Path(os.getenv("PRIVATE_MEDIA_ROOT", str(BASE_DIR / "private_media")))
if not PRIVATE_MEDIA_ROOT.is_absolute():
    PRIVATE_MEDIA_ROOT = BASE_DIR / PRIVATE_MEDIA_ROOT

VECTOR_STORE_ROOT = Path(os.getenv("VECTOR_STORE_ROOT", str(BASE_DIR / "vector_store")))
if not VECTOR_STORE_ROOT.is_absolute():
    VECTOR_STORE_ROOT = BASE_DIR / VECTOR_STORE_ROOT

# Pagination defaults
DEFAULT_PAGE_SIZE = 12
MAX_PAGE_SIZE = 100

# Bulk Photo Upload & Thumbnail Configuration (Phase 2)
MAX_PHOTO_UPLOAD_MB = int(os.getenv("MAX_PHOTO_UPLOAD_MB", "25"))
MAX_PHOTO_UPLOAD_BYTES = MAX_PHOTO_UPLOAD_MB * 1024 * 1024
MAX_ZIP_UPLOAD_MB = int(os.getenv("MAX_ZIP_UPLOAD_MB", "500"))
MAX_ZIP_UPLOAD_BYTES = MAX_ZIP_UPLOAD_MB * 1024 * 1024
MAX_ZIP_FILES = int(os.getenv("MAX_ZIP_FILES", "5000"))
MAX_ZIP_UNCOMPRESSED_MB = int(os.getenv("MAX_ZIP_UNCOMPRESSED_MB", "2048"))
MAX_ZIP_UNCOMPRESSED_BYTES = MAX_ZIP_UNCOMPRESSED_MB * 1024 * 1024
MAX_ZIP_COMPRESSION_RATIO = int(os.getenv("MAX_ZIP_COMPRESSION_RATIO", "100"))
DATA_UPLOAD_MAX_NUMBER_FILES = int(os.getenv("DATA_UPLOAD_MAX_NUMBER_FILES", "2000"))

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
THUMBNAIL_SIZE = (
    int(os.getenv("THUMBNAIL_WIDTH", "300")),
    int(os.getenv("THUMBNAIL_HEIGHT", "300")),
)

# Future S3-Compatible Private Object Storage (when STORAGE_BACKEND=s3)
AWS_STORAGE_BUCKET_NAME = os.getenv("AWS_STORAGE_BUCKET_NAME", "")
AWS_S3_REGION_NAME = os.getenv("AWS_S3_REGION_NAME", "")
AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL", "")
AWS_DEFAULT_ACL = "private"
AWS_QUERYSTRING_AUTH = True

# Phase 3 & 4: AI Face Detection (SCRFD) & Recognition (ArcFace + FAISS)
INSIGHTFACE_MODEL_NAME = os.getenv("INSIGHTFACE_MODEL_NAME", "buffalo_l").strip()
INSIGHTFACE_MODEL_ROOT = Path(
    os.getenv("INSIGHTFACE_MODEL_ROOT", str(BASE_DIR / "models" / "insightface"))
)
if not INSIGHTFACE_MODEL_ROOT.is_absolute():
    INSIGHTFACE_MODEL_ROOT = BASE_DIR / INSIGHTFACE_MODEL_ROOT

FACE_DETECTION_PROVIDERS = env_list(
    "FACE_DETECTION_PROVIDERS",
    default=["CPUExecutionProvider"],
)
FACE_DETECTION_CONFIDENCE_THRESHOLD = float(
    os.getenv("FACE_DETECTION_CONFIDENCE_THRESHOLD", "0.5")
)
FACE_DETECTION_DET_SIZE = int(os.getenv("FACE_DETECTION_DET_SIZE", "640"))
FACE_DETECTION_MIN_FACE_PX = int(os.getenv("FACE_DETECTION_MIN_FACE_PX", "20"))
FACE_DETECTION_BATCH_SIZE = int(os.getenv("FACE_DETECTION_BATCH_SIZE", "50"))
FACE_DETECTION_STALE_MINUTES = int(os.getenv("FACE_DETECTION_STALE_MINUTES", "30"))
AUTO_DETECT_FACES_ON_UPLOAD = env_bool("AUTO_DETECT_FACES_ON_UPLOAD", default=True)

ARCFACE_MODEL_NAME = os.getenv("ARCFACE_MODEL_NAME", INSIGHTFACE_MODEL_NAME).strip()
ARCFACE_MODEL_VERSION = os.getenv("ARCFACE_MODEL_VERSION", "buffalo_l_r50_v1").strip()
EMBEDDING_DIMENSION = int(os.getenv("EMBEDDING_DIMENSION", "512"))
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "64"))
EMBEDDING_STORAGE_BACKEND = os.getenv("EMBEDDING_STORAGE_BACKEND", "vector_store").strip().lower()
FAISS_INDEX_TYPE = os.getenv("FAISS_INDEX_TYPE", "IndexFlatIP").strip()
AUTO_EMBED_ON_DETECTION = env_bool("AUTO_EMBED_ON_DETECTION", default=False)

# Phase 5, 6 & 8: Customer Selfie Search, Downloads, Caching & Rate Limiting
# Note: FACE_SEARCH_SIMILARITY_THRESHOLD is a starting value that should be calibrated
# against representative event photographs and verified matches.
FACE_SEARCH_SIMILARITY_THRESHOLD = float(os.getenv("FACE_SEARCH_SIMILARITY_THRESHOLD", "0.40"))
FACE_SEARCH_TOP_K = int(os.getenv("FACE_SEARCH_TOP_K", "100"))
SELFIE_MAX_UPLOAD_MB = int(os.getenv("SELFIE_MAX_UPLOAD_MB", "10"))
SELFIE_MAX_UPLOAD_BYTES = SELFIE_MAX_UPLOAD_MB * 1024 * 1024
SELFIE_RETENTION_MINUTES = int(os.getenv("SELFIE_RETENTION_MINUTES", "5"))
SELFIE_MIN_BLUR_LAPLACIAN = float(os.getenv("SELFIE_MIN_BLUR_LAPLACIAN", "25.0"))
SELFIE_MIN_BRIGHTNESS = float(os.getenv("SELFIE_MIN_BRIGHTNESS", "35.0"))
SELFIE_MAX_BRIGHTNESS = float(os.getenv("SELFIE_MAX_BRIGHTNESS", "235.0"))
SELFIE_MIN_FACE_PX = int(os.getenv("SELFIE_MIN_FACE_PX", "60"))

DOWNLOAD_RATE_LIMIT_PER_MINUTE = int(os.getenv("DOWNLOAD_RATE_LIMIT_PER_MINUTE", "30"))
SEARCH_RATE_LIMIT_PER_MINUTE = int(os.getenv("SEARCH_RATE_LIMIT_PER_MINUTE", "15"))
MAX_ZIP_DOWNLOAD_PHOTOS = int(os.getenv("MAX_ZIP_DOWNLOAD_PHOTOS", "200"))

REDIS_CACHE_URL = os.getenv("REDIS_CACHE_URL", "redis://127.0.0.1:6379/2")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
    }
}

# Celery & Redis (used in Phase 2+ for background photo & AI indexing)
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
if CELERY_BROKER_URL.startswith("rediss://") and "ssl_cert_reqs=" not in CELERY_BROKER_URL:
    import ssl

    CELERY_BROKER_USE_SSL = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
if CELERY_RESULT_BACKEND.startswith("rediss://") and "ssl_cert_reqs=" not in CELERY_RESULT_BACKEND:
    import ssl

    CELERY_REDIS_BACKEND_USE_SSL = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

# Session security hardening
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[{asctime}] {levelname} {name} | {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.getenv("LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "apps": {
            "handlers": ["console"],
            "level": os.getenv("APP_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
    },
}
