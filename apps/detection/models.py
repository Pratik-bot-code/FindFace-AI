"""Database models for AI face detection results."""

from django.db import models

from apps.core.models import TimeStampedUUIDModel


class DetectedFace(TimeStampedUUIDModel):
    """Stores bounding box, confidence, quality, and 5-point landmarks for a detected face."""

    photo = models.ForeignKey(
        "photos.Photo",
        on_delete=models.CASCADE,
        related_name="detected_faces",
    )
    face_number = models.PositiveIntegerField()
    x1 = models.IntegerField()
    y1 = models.IntegerField()
    x2 = models.IntegerField()
    y2 = models.IntegerField()
    confidence = models.FloatField(db_index=True)
    face_width = models.PositiveIntegerField()
    face_height = models.PositiveIntegerField()
    quality_score = models.FloatField(null=True, blank=True)
    # 5-point SCRFD landmarks [[x, y], ...] in oriented pixel coordinates for Phase 4 alignment
    landmarks = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ("face_number",)
        constraints = [
            models.UniqueConstraint(
                fields=("photo", "face_number"),
                name="uniq_photo_face_number",
            ),
        ]
        indexes = [
            models.Index(fields=("photo", "confidence")),
            models.Index(fields=("photo", "face_number")),
        ]

    def __str__(self) -> str:
        return f"DetectedFace(photo={self.photo_id} #{self.face_number} conf={self.confidence:.2f})"
