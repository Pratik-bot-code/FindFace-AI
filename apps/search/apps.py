"""AppConfig for search."""

from django.apps import AppConfig


class SearchConfig(AppConfig):
    """Configuration for customer selfie search, matching, and secure downloads."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.search"
    verbose_name = "Customer Face Search & Gallery"
