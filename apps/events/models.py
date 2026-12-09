"""Event models and event-level authorization policies."""

import uuid

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.urls import reverse
from django.utils.text import slugify

from apps.core.models import TimeStampedUUIDModel

DEFAULT_CONSENT_NOTICE = (
    "By uploading or capturing a selfie, you explicitly consent to temporary facial "
    "feature extraction solely to locate your matching photographs in this event. "
    "Your selfie is processed transiently and deleted immediately after search."
)


class Event(TimeStampedUUIDModel):
    """Represents a photography event with isolated storage and authorization rules."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    class AccessMode(models.TextChoices):
        PASSCODE = "passcode", "Passcode Protected"
        INVITE_ONLY = "invite_only", "Invite Token Only"
        OPEN_WITH_LINK = "open_with_link", "Open With Direct Link"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="events",
    )
    name = models.CharField(max_length=180)
    slug = models.SlugField(max_length=210, unique=True)
    description = models.TextField(blank=True)
    event_date = models.DateField(db_index=True)
    location = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    # Event-level authorization
    access_mode = models.CharField(
        max_length=20,
        choices=AccessMode.choices,
        default=AccessMode.PASSCODE,
    )
    access_code_hash = models.CharField(max_length=128, blank=True)
    invite_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    # Biometric privacy & explicit consent
    require_biometric_consent = models.BooleanField(default=True)
    consent_notice = models.TextField(default=DEFAULT_CONSENT_NOTICE)

    # Customer search & download controls (Phase 5 & 6)
    allow_customer_search = models.BooleanField(default=True)
    allow_customer_downloads = models.BooleanField(default=True)

    # Summary counters (photo binaries & FAISS vectors are NEVER stored in PostgreSQL)
    total_photos = models.PositiveIntegerField(default=0)
    processed_photos = models.PositiveIntegerField(default=0)
    total_faces = models.PositiveIntegerField(default=0)
    faiss_index_status = models.CharField(max_length=24, default="not_built")

    class Meta:
        ordering = ("-event_date", "-created_at")
        indexes = [
            models.Index(fields=("owner", "status")),
            models.Index(fields=("status", "event_date")),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._generate_unique_slug()
        super().save(*args, **kwargs)

    def _generate_unique_slug(self) -> str:
        base_slug = slugify(self.name)[:180] or "event"
        candidate = base_slug
        counter = 1
        while Event.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            suffix = f"-{counter}"
            candidate = f"{base_slug[: 200 - len(suffix)]}{suffix}"
            counter += 1
        return candidate

    def set_access_code(self, raw_code: str) -> None:
        """Hash and store an event access code without retaining plaintext."""
        cleaned = raw_code.strip()
        if not cleaned:
            self.access_code_hash = ""
        else:
            self.access_code_hash = make_password(cleaned)

    def verify_access_code(self, raw_code: str) -> bool:
        """Verify a submitted guest passcode against the stored hash."""
        if not self.access_code_hash or not raw_code:
            return False
        return check_password(raw_code.strip(), self.access_code_hash)

    def rotate_invite_token(self) -> uuid.UUID:
        """Issue a fresh invite token, invalidating prior invite links."""
        self.invite_token = uuid.uuid4()
        self.save(update_fields=["invite_token", "updated_at"])
        return self.invite_token

    def can_be_managed_by(self, user) -> bool:
        """Return True if the user owns this event or is a platform admin."""
        if not user or not user.is_authenticated or not user.is_event_admin:
            return False
        return bool(user.is_platform_admin or self.owner_id == user.id)

    @property
    def is_guest_accessible(self) -> bool:
        """Only active events can be unlocked by guests."""
        return self.status == self.Status.ACTIVE

    @property
    def indexing_progress_percent(self) -> int:
        """Return integer percentage (0-100) of indexed photos."""
        if self.total_photos == 0:
            return 0
        return min(100, int((self.processed_photos / self.total_photos) * 100))

    @property
    def private_storage_prefix(self) -> str:
        """Logical storage key prefix for this event's private images."""
        return f"events/{self.id}/"

    @property
    def vector_store_prefix(self) -> str:
        """Logical storage prefix for this event's embeddings and FAISS index."""
        return f"events/{self.id}/"

    def get_absolute_url(self) -> str:
        return reverse("events:detail", kwargs={"pk": self.pk})

    def __str__(self) -> str:
        return f"{self.name} ({self.event_date})"
