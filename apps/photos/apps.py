"""AppConfig for photos."""

from django.apps import AppConfig


class PhotosConfig(AppConfig):
    """Configuration for bulk photo ingestion, deduplication, and private storage."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.photos"
    verbose_name = "Photos & Uploads"
