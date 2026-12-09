"""Django admin registration for search models."""

from django.contrib import admin

from .models import FaceSearchMatch, FaceSearchRequest


@admin.register(FaceSearchRequest)
class FaceSearchRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "status",
        "model_version",
        "result_count",
        "consent_granted",
        "created_at",
        "completed_at",
    )
    list_filter = ("status", "consent_granted", "model_version")
    readonly_fields = ("id", "created_at", "updated_at", "completed_at")


@admin.register(FaceSearchMatch)
class FaceSearchMatchAdmin(admin.ModelAdmin):
    list_display = ("search_request", "event", "photo", "rank", "similarity_score")
    list_filter = ("event",)
