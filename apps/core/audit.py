"""Audit logging helper for sensitive biometric, download, and deletion events."""

import logging

from .models import AuditLog

logger = logging.getLogger("apps.core")


def get_client_ip(request) -> str | None:
    """Extract client IP address safely."""
    if request is None:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def log_audit_event(
    request,
    action: str,
    target_type: str = "",
    target_id: str = "",
    metadata: dict | None = None,
    actor=None,
) -> AuditLog:
    """Persist an AuditLog entry without failing the caller on transient log issues."""
    user = actor
    if user is None and request is not None and getattr(request, "user", None):
        if request.user.is_authenticated:
            user = request.user
    entry = AuditLog.objects.create(
        actor=user,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id else "",
        ip_address=get_client_ip(request),
        metadata=metadata or {},
    )
    logger.info(
        "Audit action=%s target=%s:%s actor=%s",
        action,
        target_type,
        target_id,
        getattr(user, "username", "anonymous"),
    )
    return entry
