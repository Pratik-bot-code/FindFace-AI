"""Django admin registration for Event model."""

from django.contrib import admin

from .models import Event


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    """Admin configuration for Event records."""

    list_display = (
        "name",
        "event_date",
        "owner",
        "status",
        "access_mode",
        "total_photos",
        "processed_photos",
    )
    list_filter = ("status", "access_mode", "event_date")
    search_fields = ("name", "slug", "location", "owner__username")
    readonly_fields = ("id", "slug", "invite_token", "created_at", "updated_at")
