"""Django admin registration for DetectedFace."""

from django.contrib import admin

from .models import DetectedFace


@admin.register(DetectedFace)
class DetectedFaceAdmin(admin.ModelAdmin):
    list_display = (
        "photo",
        "face_number",
        "confidence",
        "face_width",
        "face_height",
        "quality_score",
        "created_at",
    )
    list_filter = ("created_at",)
    search_fields = ("photo__sha256",)
    readonly_fields = ("id", "created_at", "updated_at")
