"""Celery background tasks for SCRFD face detection."""

import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.photos.models import Photo, UploadBatch, UploadItem

logger = logging.getLogger("apps.detection")


@shared_task(bind=True, max_retries=3, default_retry_delay=5)
def detect_faces_for_photo(self, photo_id: str, force: bool = False) -> str:
    """Detect all faces in a Photo asynchronously with idempotency and retries."""
    from .services import run_face_detection_for_photo

    photo = Photo.objects.filter(pk=photo_id).first()
    if not photo:
        logger.warning("Photo=%s not found for face detection", photo_id)
        return "missing"

    try:
        updated = run_face_detection_for_photo(photo_id, force=force)
        if (
            settings.AUTO_EMBED_ON_DETECTION
            and updated.face_detection_status == Photo.FaceDetectionStatus.COMPLETED
        ):
            from apps.indexing.tasks import generate_embeddings_for_photo

            generate_embeddings_for_photo.delay(str(updated.id))
        return updated.face_detection_status
    except Exception as exc:
        if self.request.retries < self.max_retries:
            countdown = 2 ** (self.request.retries + 1)
            logger.warning(
                "Retrying face detection for photo=%s attempt=%s in %ss",
                photo_id,
                self.request.retries + 1,
                countdown,
            )
            raise self.retry(exc=exc, countdown=countdown) from exc

        Photo.objects.filter(pk=photo_id).update(
            face_detection_status=Photo.FaceDetectionStatus.FAILED,
            detection_error=f"Detection failed after retries: {exc}",
            updated_at=timezone.now(),
        )
        raise


@shared_task
def detect_faces_for_batch(batch_id: str, force: bool = False) -> int:
    """Dispatch face detection for all unique photos in an UploadBatch in controlled chunks."""
    batch = UploadBatch.objects.filter(pk=batch_id).first()
    if not batch:
        logger.warning("UploadBatch=%s not found for batch detection", batch_id)
        return 0

    chunk_size = int(settings.FACE_DETECTION_BATCH_SIZE)
    photo_qs = (
        UploadItem.objects.filter(
            batch=batch,
            photo__isnull=False,
        )
        .values_list("photo_id", flat=True)
        .distinct()
    )
    if not force:
        photo_qs = photo_qs.filter(
            photo__face_detection_status__in=[
                Photo.FaceDetectionStatus.PENDING,
                Photo.FaceDetectionStatus.FAILED,
            ]
        )

    dispatched = 0
    for photo_id in photo_qs.iterator(chunk_size=chunk_size):
        detect_faces_for_photo.delay(str(photo_id), force=force)
        dispatched += 1

    logger.info("Dispatched %s face detection task(s) for UploadBatch=%s", dispatched, batch_id)
    return dispatched


@shared_task
def retry_failed_detection(photo_id: str) -> str:
    """Reset a failed or interrupted photo detection and re-enqueue processing."""
    photo = Photo.objects.filter(pk=photo_id).first()
    if not photo:
        return "missing"

    if photo.face_detection_status not in {
        Photo.FaceDetectionStatus.FAILED,
        Photo.FaceDetectionStatus.PROCESSING,
        Photo.FaceDetectionStatus.PENDING,
    }:
        return photo.face_detection_status

    photo.face_detection_status = Photo.FaceDetectionStatus.PENDING
    photo.detection_error = ""
    photo.save(update_fields=["face_detection_status", "detection_error", "updated_at"])
    detect_faces_for_photo.delay(str(photo.id), force=True)
    return "queued"
