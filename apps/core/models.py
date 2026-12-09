"""Abstract base models and audit log shared across FaceFind AI apps."""

import uuid

from django.conf import settings
from django.db import models


class TimeStampedUUIDModel(models.Model):
    """Abstract base model providing a UUID primary key and audit timestamps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class AuditLog(TimeStampedUUIDModel):
    """Immutable audit trail for biometric consent, searches, downloads, and deletions."""

    class Action(models.TextChoices):
        BIOMETRIC_CONSENT = "biometric_consent", "Biometric Consent Granted"
        SELFIE_SEARCH = "selfie_search", "Selfie Search Executed"
        PHOTO_DOWNLOAD = "photo_download", "Photo Downloaded"
        ZIP_DOWNLOAD = "zip_download", "ZIP Archive Downloaded"
        DATA_DELETION = "data_deletion", "Customer Data Deleted"
        AUTH_EVENT = "auth_event", "Authentication Event"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    action = models.CharField(max_length=32, choices=Action.choices, db_index=True)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("action", "created_at")),
            models.Index(fields=("actor", "created_at")),
        ]

    def __str__(self) -> str:
        return f"AuditLog({self.action} actor={self.actor_id} target={self.target_id})"
