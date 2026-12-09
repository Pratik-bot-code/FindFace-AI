"""Models for customer face search requests, consent tracking, and matched results."""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class FaceSearchRequest(TimeStampedUUIDModel):
    """Tracks an authorized customer's selfie search request and temporary selfie lifecycle."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="face_searches",
    )
    session_key = models.CharField(max_length=64, blank=True, db_index=True)
    authorized_event_ids = models.JSONField(default=list)

    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    consent_granted = models.BooleanField(default=False)
    consent_timestamp = models.DateTimeField(null=True, blank=True)

    # Stored in private storage only during active processing, then deleted
    temp_selfie_key = models.CharField(max_length=255, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)

    model_name = models.CharField(max_length=100)
    model_version = models.CharField(max_length=100, db_index=True)
    similarity_threshold = models.FloatField(default=0.40)

    result_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("user", "created_at")),
            models.Index(fields=("session_key", "created_at")),
            models.Index(fields=("status", "expires_at")),
        ]

    def __str__(self) -> str:
        return f"FaceSearchRequest({self.id} {self.status} matches={self.result_count})"


class FaceSearchMatch(TimeStampedUUIDModel):
    """Stores an authorized photo match from a FaceSearchRequest (never exposes vectors)."""

    search_request = models.ForeignKey(
        FaceSearchRequest,
        on_delete=models.CASCADE,
        related_name="matches",
    )
    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        related_name="search_matches",
    )
    photo = models.ForeignKey(
        "photos.Photo",
        on_delete=models.CASCADE,
        related_name="search_matches",
    )
    event_photo = models.ForeignKey(
        "photos.EventPhoto",
        on_delete=models.CASCADE,
        related_name="search_matches",
    )
    matched_face = models.ForeignKey(
        "detection.DetectedFace",
        on_delete=models.CASCADE,
        related_name="search_matches",
    )
    similarity_score = models.FloatField(db_index=True)
    rank = models.PositiveIntegerField()

    class Meta:
        ordering = ("rank", "-similarity_score")
        constraints = [
            models.UniqueConstraint(
                fields=("search_request", "event", "photo"),
                name="uniq_search_event_photo_match",
            ),
        ]
        indexes = [
            models.Index(fields=("search_request", "event", "rank")),
        ]

    @property
    def confidence_label(self) -> str:
        """Human-friendly match confidence phrasing without claiming absolute identity."""
        if self.similarity_score >= 0.65:
            return "High Visual Similarity"
        if self.similarity_score >= 0.48:
            return "Moderate Visual Similarity"
        return "Possible Visual Similarity"

    def __str__(self) -> str:
        return f"Match(#{self.rank} score={self.similarity_score:.3f})"
