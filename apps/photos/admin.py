"""Django admin registration for photos models."""

from django.contrib import admin

from .models import EventPhoto, Photo, Thumbnail, UploadBatch, UploadItem


@admin.register(Photo)
class PhotoAdmin(admin.ModelAdmin):
    list_display = ("sha256", "image_format", "width", "height", "file_size", "processing_status")
    list_filter = ("processing_status", "image_format")
    search_fields = ("sha256", "storage_key")
    readonly_fields = ("id", "sha256", "storage_key", "created_at", "updated_at")


@admin.register(EventPhoto)
class EventPhotoAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "event", "photo", "uploaded_by", "created_at")
    list_filter = ("event",)
    search_fields = ("original_filename", "photo__sha256")


@admin.register(Thumbnail)
class ThumbnailAdmin(admin.ModelAdmin):
    list_display = ("photo", "status", "width", "height", "file_size")
    list_filter = ("status",)


@admin.register(UploadBatch)
class UploadBatchAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "event",
        "source_type",
        "status",
        "total_files",
        "processed_files",
        "unique_photos_added",
        "duplicate_files_count",
        "failed_files_count",
    )
    list_filter = ("status", "source_type", "event")


@admin.register(UploadItem)
class UploadItemAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "batch", "status", "retry_count", "created_at")
    list_filter = ("status",)
    search_fields = ("original_filename", "sha256")
