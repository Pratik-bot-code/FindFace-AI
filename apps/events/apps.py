"""AppConfig for events."""

from django.apps import AppConfig


class EventsConfig(AppConfig):
    """Configuration for event management and event-level authorization."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.events"
    verbose_name = "Events"
