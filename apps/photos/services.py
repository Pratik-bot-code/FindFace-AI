"""Core business services for bulk upload staging, SHA-256 deduplication, and safe deletion."""

import logging

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.storage import (
    delete_private_file,
    open_private_file,
    save_private_bytes,
    save_private_bytes_overwrite,
)
from apps.events.models import Event

from .models import EventPhoto, Photo, Thumbnail, UploadBatch, UploadItem
from .thumbnails import create_or_regenerate_thumbnail
from .validators import (
    ImageValidationError,
    safe_extract_zip_entries,
    sanitize_filename,
    validate_image_bytes,
)

logger = logging.getLogger("apps.photos")


def build_staging_key(batch_id, item_id) -> str:
    """Return a deterministic temporary staging key inside private storage."""
    return f"staging/{batch_id}/{item_id}.bin"


def sync_event_photo_counters(event: Event) -> None:
    """Recalculate event-level total, processed photo, and detected face counts accurately."""
    total = EventPhoto.objects.filter(event=event).count()
    processed = EventPhoto.objects.filter(
        event=event,
        photo__processing_status=Photo.ProcessingStatus.COMPLETED,
    ).count()
    total_faces = (
        EventPhoto.objects.filter(event=event).aggregate(total=Sum("photo__face_count"))[
            "total"
        ]
        or 0
    )
    Event.objects.filter(pk=event.pk).update(
        total_photos=total,
        processed_photos=processed,
        total_faces=total_faces,
        updated_at=timezone.now(),
    )


def refresh_batch_status(batch: UploadBatch) -> UploadBatch:
    """Recompute UploadBatch counters and final status from its UploadItems."""
    items = batch.items.all()
    total = items.count()
    completed = items.filter(status=UploadItem.Status.COMPLETED).count()
    duplicates = items.filter(status=UploadItem.Status.DUPLICATE).count()
    failed = items.filter(status=UploadItem.Status.FAILED).count()
    processed = completed + duplicates + failed

    if processed < total:
        status = UploadBatch.Status.PROCESSING if processed > 0 else UploadBatch.Status.PENDING
        completed_at = None
    elif failed == total and total > 0:
        status = UploadBatch.Status.FAILED
        completed_at = timezone.now()
    elif failed > 0:
        status = UploadBatch.Status.COMPLETED_WITH_ERRORS
        completed_at = timezone.now()
    else:
        status = UploadBatch.Status.COMPLETED
        completed_at = timezone.now()

    UploadBatch.objects.filter(pk=batch.pk).update(
        total_files=total,
        processed_files=processed,
        duplicate_files_count=duplicates,
        failed_files_count=failed,
        status=status,
        completed_at=completed_at,
        updated_at=timezone.now(),
    )
    batch.refresh_from_db()
    return batch


def stage_uploaded_files(event: Event, user, uploaded_files: list) -> UploadBatch:
    """Stage multiple uploaded image files into private storage for async processing."""
    with transaction.atomic():
        batch = UploadBatch.objects.create(
            event=event,
            uploaded_by=user,
            source_type=UploadBatch.SourceType.FILES,
            status=UploadBatch.Status.PENDING,
            total_files=len(uploaded_files),
        )
        for uploaded_file in uploaded_files:
            raw_bytes = uploaded_file.read()
            item = UploadItem.objects.create(
                batch=batch,
                event=event,
                original_filename=sanitize_filename(uploaded_file.name),
                file_size=len(raw_bytes),
                status=UploadItem.Status.PENDING,
            )
            staging_key = build_staging_key(batch.id, item.id)
            save_private_bytes_overwrite(staging_key, raw_bytes)
            item.staging_key = staging_key
            item.save(update_fields=["staging_key", "updated_at"])

    logger.info(
        "Staged %s file(s) in UploadBatch=%s for event=%s",
        batch.total_files,
        batch.id,
        event.id,
    )
    return batch


def stage_uploaded_zip(event: Event, user, zip_uploaded_file) -> UploadBatch:
    """Safely extract a ZIP archive and stage each entry for async processing."""
    entries = safe_extract_zip_entries(zip_uploaded_file)
    with transaction.atomic():
        batch = UploadBatch.objects.create(
            event=event,
            uploaded_by=user,
            source_type=UploadBatch.SourceType.ZIP,
            status=UploadBatch.Status.PENDING,
            total_files=len(entries),
        )
        for filename, raw_bytes in entries:
            item = UploadItem.objects.create(
                batch=batch,
                event=event,
                original_filename=filename,
                file_size=len(raw_bytes),
                status=UploadItem.Status.PENDING,
            )
            staging_key = build_staging_key(batch.id, item.id)
            save_private_bytes_overwrite(staging_key, raw_bytes)
            item.staging_key = staging_key
            item.save(update_fields=["staging_key", "updated_at"])

    logger.info(
        "Safely staged %s ZIP entries in UploadBatch=%s for event=%s",
        batch.total_files,
        batch.id,
        event.id,
    )
    return batch


def _get_or_create_deduplicated_photo(info, raw_bytes: bytes) -> tuple[Photo, bool]:
    """Fetch existing Photo by SHA-256 or store original bytes and create Photo safely."""
    existing = Photo.objects.filter(sha256=info.sha256).first()
    if existing:
        return existing, False

    storage_key = Photo.build_storage_key(info.sha256, info.image_format)
    save_private_bytes(storage_key, raw_bytes)

    try:
        with transaction.atomic():
            photo = Photo.objects.create(
                sha256=info.sha256,
                storage_key=storage_key,
                image_format=info.image_format,
                mime_type=info.mime_type,
                width=info.width,
                height=info.height,
                file_size=info.file_size,
                processing_status=Photo.ProcessingStatus.COMPLETED,
                processed_at=timezone.now(),
            )
            return photo, True
    except IntegrityError:
        # Another worker inserted the same SHA-256 concurrently; reuse the winner.
        return Photo.objects.get(sha256=info.sha256), False


def process_upload_item(upload_item_id, generate_thumb_sync: bool = False) -> UploadItem:
    """Validate, SHA-256 deduplicate, store, and link a staged UploadItem."""
    with transaction.atomic():
        item = UploadItem.objects.select_for_update().select_related("batch", "event").get(
            pk=upload_item_id
        )
        if item.status in {UploadItem.Status.COMPLETED, UploadItem.Status.DUPLICATE}:
            return item
        item.status = UploadItem.Status.PROCESSING
        item.error_message = ""
        item.save(update_fields=["status", "error_message", "updated_at"])

    if not item.staging_key:
        item.status = UploadItem.Status.FAILED
        item.error_message = "Missing staged upload payload."
        item.save(update_fields=["status", "error_message", "updated_at"])
        refresh_batch_status(item.batch)
        return item

    try:
        with open_private_file(item.staging_key) as staged_handle:
            raw_bytes = staged_handle.read()

        info = validate_image_bytes(raw_bytes)
        item.sha256 = info.sha256

        photo, photo_created = _get_or_create_deduplicated_photo(info, raw_bytes)

        with transaction.atomic():
            _, event_link_created = EventPhoto.objects.get_or_create(
                event=item.event,
                photo=photo,
                defaults={
                    "uploaded_by": item.batch.uploaded_by,
                    "original_filename": item.original_filename,
                },
            )
            item.photo = photo
            if event_link_created:
                item.status = UploadItem.Status.COMPLETED
                if photo_created:
                    UploadBatch.objects.filter(pk=item.batch_id).update(
                        unique_photos_added=F("unique_photos_added") + 1
                    )
            else:
                item.status = UploadItem.Status.DUPLICATE

            item.error_message = ""
            item.save(update_fields=["photo", "sha256", "status", "error_message", "updated_at"])

        # Remove temporary staging file once persisted to deduplicated storage
        delete_private_file(item.staging_key)
        item.staging_key = ""
        item.save(update_fields=["staging_key", "updated_at"])

        if generate_thumb_sync:
            create_or_regenerate_thumbnail(photo)

        sync_event_photo_counters(item.event)
        refresh_batch_status(item.batch)
        logger.info(
            "Processed UploadItem=%s status=%s sha256=%s photo_created=%s",
            item.id,
            item.status,
            info.sha256[:12],
            photo_created,
        )
        return item

    except ImageValidationError as exc:
        delete_private_file(item.staging_key)
        item.staging_key = ""
        item.status = UploadItem.Status.FAILED
        item.error_message = str(exc)
        item.save(update_fields=["staging_key", "status", "error_message", "updated_at"])
        refresh_batch_status(item.batch)
        logger.warning("Validation failed for UploadItem=%s: %s", item.id, exc)
        return item

    except Exception as exc:
        item.status = UploadItem.Status.FAILED
        item.error_message = str(exc)
        item.save(update_fields=["status", "error_message", "updated_at"])
        refresh_batch_status(item.batch)
        logger.exception("Unexpected error processing UploadItem=%s", item.id)
        raise


def delete_event_photo(event_photo: EventPhoto) -> bool:
    """Safely remove an EventPhoto; delete private files only if no other event references Photo."""
    with transaction.atomic():
        photo = Photo.objects.select_for_update().get(pk=event_photo.photo_id)
        event = event_photo.event
        orig_key = photo.storage_key
        thumb_key = (
            Thumbnail.objects.filter(photo=photo)
            .values_list("storage_key", flat=True)
            .first()
        )

        event_photo.delete()
        sync_event_photo_counters(event)

        still_referenced = EventPhoto.objects.filter(photo=photo).exists()
        if not still_referenced:
            photo_id = photo.id
            photo.delete()
            transaction.on_commit(lambda: delete_private_file(orig_key))
            if thumb_key:
                transaction.on_commit(lambda: delete_private_file(thumb_key))
            logger.info("Deleted unreferenced Photo=%s and private files", photo_id)
            return True

    logger.info(
        "Removed EventPhoto link for Photo=%s; retained original (still used by another event)",
        photo.id,
    )
    return False
