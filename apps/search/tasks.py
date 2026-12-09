"""Celery tasks for asynchronous customer selfie search and retention cleanup."""

import logging

from celery import shared_task
from django.db.models import F
from django.utils import timezone

from .models import FaceSearchRequest
from .services import cleanup_expired_selfies, create_face_search_request, execute_face_search

logger = logging.getLogger("apps.search")


def create_face_search(
    request,
    raw_selfie_bytes: bytes,
    authorized_events: list,
    consent_granted: bool,
) -> FaceSearchRequest:
    """Create a FaceSearchRequest and dispatch background Celery processing."""
    search_req = create_face_search_request(
        request=request,
        raw_selfie_bytes=raw_selfie_bytes,
        authorized_events=authorized_events,
        consent_granted=consent_granted,
    )
    process_face_search.delay(str(search_req.id))
    return search_req


@shared_task(bind=True, max_retries=2, default_retry_delay=3)
def process_face_search(self, search_id: str) -> str:
    """Process a customer selfie search asynchronously with retry handling."""
    if not FaceSearchRequest.objects.filter(pk=search_id).exists():
        logger.warning("FaceSearchRequest=%s disappeared before processing", search_id)
        return "missing"

    try:
        req = execute_face_search(search_id)
        return req.status
    except Exception as exc:
        FaceSearchRequest.objects.filter(pk=search_id).update(
            retry_count=F("retry_count") + 1
        )
        if self.request.retries < self.max_retries:
            countdown = 2 ** (self.request.retries + 1)
            logger.warning(
                "Retrying FaceSearchRequest=%s attempt=%s in %ss",
                search_id,
                self.request.retries + 1,
                countdown,
            )
            raise self.retry(exc=exc, countdown=countdown) from exc

        FaceSearchRequest.objects.filter(pk=search_id).update(
            status=FaceSearchRequest.Status.FAILED,
            error_message=f"Search failed after retries: {exc}",
            completed_at=timezone.now(),
        )
        raise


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


@shared_task
def clean_expired_search_data() -> int:
    """Periodic Celery task deleting expired temporary selfie files."""
    return cleanup_expired_selfies()
