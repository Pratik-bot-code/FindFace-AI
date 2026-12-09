"""AppConfig for detection."""

from django.apps import AppConfig


class DetectionConfig(AppConfig):
    """Configuration for SCRFD AI face detection."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.detection"
    verbose_name = "AI Face Detection"
