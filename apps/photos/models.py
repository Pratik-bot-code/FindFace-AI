"""Database models for deduplicated private photos, thumbnails, and upload batches."""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel

FORMAT_EXTENSION_MAP = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
}

FORMAT_MIME_MAP = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


class Photo(TimeStampedUUIDModel):
    """Globally deduplicated original photograph metadata (never stores raw bytes)."""

    class ProcessingStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class FaceDetectionStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        NO_FACES = "no_faces", "No Faces"
        FAILED = "failed", "Failed"

    sha256 = models.CharField(max_length=64, unique=True, db_index=True)
    storage_key = models.CharField(max_length=255, unique=True)
    image_format = models.CharField(max_length=16)
    mime_type = models.CharField(max_length=64)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    oriented_width = models.PositiveIntegerField(default=0)
    oriented_height = models.PositiveIntegerField(default=0)
    file_size = models.BigIntegerField()

    processing_status = models.CharField(
        max_length=16,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    processed_at = models.DateTimeField(null=True, blank=True)

    # Phase 3 Face Detection tracking
    face_detection_status = models.CharField(
        max_length=16,
        choices=FaceDetectionStatus.choices,
        default=FaceDetectionStatus.PENDING,
        db_index=True,
    )
    face_count = models.PositiveIntegerField(default=0)
    detection_duration_ms = models.PositiveIntegerField(null=True, blank=True)
    detection_error = models.TextField(blank=True)
    detected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("processing_status", "created_at")),
            models.Index(fields=("face_detection_status", "created_at")),
        ]

    @staticmethod
    def build_storage_key(sha256_hex: str, image_format: str) -> str:
        """Build a deterministic storage key independent of user filenames."""
        ext = FORMAT_EXTENSION_MAP.get(image_format.upper(), "bin")
        return f"originals/{sha256_hex[:2]}/{sha256_hex[2:4]}/{sha256_hex}.{ext}"

    @property
    def has_completed_thumbnail(self) -> bool:
        """Return True if a completed Thumbnail record exists without raising DoesNotExist."""
        try:
            return self.thumbnail.status == Thumbnail.Status.COMPLETED
        except Thumbnail.DoesNotExist:
            return False

    def __str__(self) -> str:
        return f"Photo({self.sha256[:12]}... {self.width}x{self.height})"


class EventPhoto(TimeStampedUUIDModel):
    """Links a deduplicated Photo to a specific Event."""

    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        related_name="event_photos",
    )
    photo = models.ForeignKey(
        Photo,
        on_delete=models.CASCADE,
        related_name="event_links",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_event_photos",
    )
    original_filename = models.CharField(max_length=255)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("event", "photo"),
                name="uniq_event_photo",
            ),
        ]
        indexes = [
            models.Index(fields=("event", "created_at")),
            models.Index(fields=("event", "original_filename")),
        ]

    def __str__(self) -> str:
        return f"{self.original_filename} -> {self.event_id}"


class Thumbnail(TimeStampedUUIDModel):
    """Metadata for an asynchronously generated 300x300 thumbnail."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    photo = models.OneToOneField(
        Photo,
        on_delete=models.CASCADE,
        related_name="thumbnail",
    )
    storage_key = models.CharField(max_length=255, unique=True)
    image_format = models.CharField(max_length=16, default="WEBP")
    mime_type = models.CharField(max_length=64, default="image/webp")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    file_size = models.BigIntegerField(default=0)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)
    generated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @staticmethod
    def build_storage_key(sha256_hex: str) -> str:
        """Build a separate deterministic storage key for thumbnails."""
        return f"thumbnails/{sha256_hex[:2]}/{sha256_hex[2:4]}/{sha256_hex}_300x300.webp"

    def __str__(self) -> str:
        return f"Thumbnail({self.photo_id} {self.status})"


class UploadBatch(TimeStampedUUIDModel):
    """Tracks a bulk upload (multi-file or ZIP) into an event."""

    class SourceType(models.TextChoices):
        FILES = "files", "Multiple Files"
        ZIP = "zip", "ZIP Archive"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        COMPLETED_WITH_ERRORS = "completed_with_errors", "Completed With Errors"
        FAILED = "failed", "Failed"

    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        related_name="upload_batches",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="upload_batches",
    )
    source_type = models.CharField(
        max_length=16,
        choices=SourceType.choices,
        default=SourceType.FILES,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    total_files = models.PositiveIntegerField(default=0)
    processed_files = models.PositiveIntegerField(default=0)
    unique_photos_added = models.PositiveIntegerField(default=0)
    duplicate_files_count = models.PositiveIntegerField(default=0)
    failed_files_count = models.PositiveIntegerField(default=0)
    error_summary = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("event", "status", "created_at")),
        ]

    @property
    def progress_percent(self) -> int:
        if self.total_files == 0:
            return 100 if self.status != self.Status.PENDING else 0
        return min(100, int((self.processed_files / self.total_files) * 100))

    def __str__(self) -> str:
        return f"UploadBatch({self.id} {self.status})"


class UploadItem(TimeStampedUUIDModel):
    """Tracks an individual file inside an UploadBatch."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        DUPLICATE = "duplicate", "Duplicate"
        FAILED = "failed", "Failed"

    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.CASCADE,
        related_name="items",
    )
    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        related_name="upload_items",
    )
    photo = models.ForeignKey(
        Photo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="upload_items",
    )
    original_filename = models.CharField(max_length=255)
    file_size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    staging_key = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)
    retry_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=("batch", "status")),
            models.Index(fields=("event", "status")),
        ]

    def __str__(self) -> str:
        return f"UploadItem({self.original_filename} {self.status})"
