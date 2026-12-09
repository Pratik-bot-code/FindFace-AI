"""Custom user model for FaceFind AI."""

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user supporting event admins, platform admins, and guests."""

    class Role(models.TextChoices):
        PLATFORM_ADMIN = "platform_admin", "Platform Admin"
        EVENT_ADMIN = "event_admin", "Event Admin"
        ATTENDEE = "attendee", "Attendee"

    role = models.CharField(
        max_length=24,
        choices=Role.choices,
        default=Role.EVENT_ADMIN,
        db_index=True,
    )
    organization = models.CharField(max_length=150, blank=True)

    @property
    def is_event_admin(self) -> bool:
        """Return True if this active user is authorized to manage events."""
        if not self.is_active:
            return False
        return bool(
            self.is_superuser
            or self.is_staff
            or self.role in {self.Role.PLATFORM_ADMIN, self.Role.EVENT_ADMIN}
        )

    @property
    def is_platform_admin(self) -> bool:
        """Return True if this active user has global cross-event access."""
        if not self.is_active:
            return False
        return bool(self.is_superuser or self.role == self.Role.PLATFORM_ADMIN)

    def __str__(self) -> str:
        return self.username
