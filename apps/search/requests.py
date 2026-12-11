"""Web-safe customer selfie search request creation and status helpers."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.core.audit import log_audit_event
from apps.core.models import AuditLog
from apps.core.storage import save_private_bytes_overwrite

from .exceptions import SelfieValidationError
from .models import FaceSearchRequest


def create_face_search_request(
    request,
    raw_selfie_bytes: bytes,
    authorized_events: list,
    consent_granted: bool,
) -> FaceSearchRequest:
    """Create a FaceSearchRequest, stage temp selfie privately, and record consent audit log."""
    if not consent_granted:
        raise SelfieValidationError(
            "Explicit biometric consent is required before processing your selfie."
        )
    if not authorized_events:
        raise SelfieValidationError(
            "You do not have access to any searchable events yet."
        )
    if not raw_selfie_bytes:
        raise SelfieValidationError("Please upload or capture a selfie image.")
    if len(raw_selfie_bytes) > settings.SELFIE_MAX_UPLOAD_BYTES:
        raise SelfieValidationError(
            f"Selfie exceeds maximum allowed size of {settings.SELFIE_MAX_UPLOAD_MB} MB."
        )

    if not request.session.session_key:
        request.session.save()
    session_key = request.session.session_key or ""
    now = timezone.now()
    expires_at = now + timedelta(minutes=int(settings.SELFIE_RETENTION_MINUTES))
    event_ids = [str(ev.id) for ev in authorized_events]

    search_req = FaceSearchRequest.objects.create(
        user=request.user if request.user.is_authenticated else None,
        session_key=session_key,
        authorized_event_ids=event_ids,
        status=FaceSearchRequest.Status.PENDING,
        consent_granted=True,
        consent_timestamp=now,
        expires_at=expires_at,
        model_name=settings.ARCFACE_MODEL_NAME,
        model_version=settings.ARCFACE_MODEL_VERSION,
        similarity_threshold=float(settings.FACE_SEARCH_SIMILARITY_THRESHOLD),
    )

    temp_key = f"temp_selfies/{search_req.id}.bin"
    save_private_bytes_overwrite(temp_key, raw_selfie_bytes)
    search_req.temp_selfie_key = temp_key
    search_req.save(update_fields=["temp_selfie_key", "updated_at"])

    log_audit_event(
        request,
        AuditLog.Action.BIOMETRIC_CONSENT,
        target_type="FaceSearchRequest",
        target_id=str(search_req.id),
        metadata={"event_count": len(event_ids)},
    )
    log_audit_event(
        request,
        AuditLog.Action.SELFIE_SEARCH,
        target_type="FaceSearchRequest",
        target_id=str(search_req.id),
        metadata={"model_version": search_req.model_version},
    )
    return search_req


def get_face_search_status(search_req: FaceSearchRequest) -> dict:
    """Return safe, customer-facing status payload (no raw vectors or internal IDs)."""
    return {
        "search_id": str(search_req.id),
        "status": search_req.status,
        "status_display": search_req.get_status_display(),
        "result_count": search_req.result_count,
        "error_message": search_req.error_message,
        "created_at": search_req.created_at.isoformat(),
        "completed_at": search_req.completed_at.isoformat() if search_req.completed_at else None,
    }
