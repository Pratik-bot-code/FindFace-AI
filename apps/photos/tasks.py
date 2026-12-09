"""Celery background tasks for photo validation, deduplication, and thumbnail creation."""

import logging

from celery import shared_task
from django.conf import settings
from django.db.models import F

from apps.core.storage import private_file_exists

from .models import Photo, Thumbnail, UploadBatch, UploadItem
from .services import process_upload_item, refresh_batch_status
from .thumbnails import create_or_regenerate_thumbnail

logger = logging.getLogger("apps.photos")


@shared_task(bind=True, max_retries=3, default_retry_delay=5)
def process_upload_item_task(self, upload_item_id: str) -> str:
    """Process a single staged UploadItem asynchronously with retry support."""
    try:
        item = process_upload_item(upload_item_id, generate_thumb_sync=False)
        if item.photo_id and item.status in {
            UploadItem.Status.COMPLETED,
            UploadItem.Status.DUPLICATE,
        }:
            thumb_done = Thumbnail.objects.filter(
                photo_id=item.photo_id,
                status=Thumbnail.Status.COMPLETED,
            ).exists()
            if not thumb_done:
                generate_thumbnail_task.delay(str(item.photo_id))

            if settings.AUTO_DETECT_FACES_ON_UPLOAD:
                from apps.detection.tasks import detect_faces_for_photo

                if item.photo.face_detection_status == Photo.FaceDetectionStatus.PENDING:
                    detect_faces_for_photo.delay(str(item.photo_id))
        return item.status
    except UploadItem.DoesNotExist:
        logger.warning("UploadItem=%s disappeared before processing", upload_item_id)
        return "missing"
    except Exception as exc:
        UploadItem.objects.filter(pk=upload_item_id).update(retry_count=F("retry_count") + 1)
        if self.request.retries < self.max_retries:
            countdown = 2 ** (self.request.retries + 1)
            logger.warning(
                "Retrying UploadItem=%s attempt=%s in %ss",
                upload_item_id,
                self.request.retries + 1,
                countdown,
            )
            raise self.retry(exc=exc, countdown=countdown) from exc

        item = UploadItem.objects.filter(pk=upload_item_id).select_related("batch").first()
        if item:
            item.status = UploadItem.Status.FAILED
            item.error_message = f"Processing failed after retries: {exc}"
            item.save(update_fields=["status", "error_message", "updated_at"])
            refresh_batch_status(item.batch)
        raise


@shared_task(bind=True, max_retries=3, default_retry_delay=5)
def generate_thumbnail_task(self, photo_id: str, force: bool = False) -> str:
    """Generate or regenerate a 300x300 thumbnail for a deduplicated Photo."""
    photo = Photo.objects.filter(pk=photo_id).first()
    if not photo:
        logger.warning("Photo=%s not found for thumbnail generation", photo_id)
        return "missing"

    try:
        thumbnail = create_or_regenerate_thumbnail(photo, force=force)
        return thumbnail.status
    except Exception as exc:
        if self.request.retries < self.max_retries:
            countdown = 2 ** (self.request.retries + 1)
            logger.warning(
                "Retrying thumbnail generation for Photo=%s attempt=%s",
                photo_id,
                self.request.retries + 1,
            )
            raise self.retry(exc=exc, countdown=countdown) from exc
        raise


def dispatch_batch_tasks(batch: UploadBatch) -> int:
    """Enqueue Celery tasks for all pending items in an UploadBatch."""
    pending_ids = list(
        batch.items.filter(status=UploadItem.Status.PENDING).values_list("id", flat=True)
    )
    if pending_ids:
        UploadBatch.objects.filter(
            pk=batch.pk,
            status=UploadBatch.Status.PENDING,
        ).update(status=UploadBatch.Status.PROCESSING)
    for item_id in pending_ids:
        process_upload_item_task.delay(str(item_id))
    return len(pending_ids)


def retry_failed_upload_item(item: UploadItem) -> bool:
    """Re-queue a failed UploadItem if its staged file is still available."""
    if item.status != UploadItem.Status.FAILED:
        return False
    if not item.staging_key or not private_file_exists(item.staging_key):
        return False

    item.status = UploadItem.Status.PENDING
    item.error_message = ""
    item.retry_count += 1
    item.save(update_fields=["status", "error_message", "retry_count", "updated_at"])
    refresh_batch_status(item.batch)
    process_upload_item_task.delay(str(item.id))
    return True
