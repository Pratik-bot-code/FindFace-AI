"""Celery background tasks for face embedding generation and FAISS index sync."""

import logging

from celery import shared_task
from django.conf import settings
from django.db.models import F

from apps.detection.models import DetectedFace
from apps.photos.models import UploadBatch, UploadItem

from .models import FaceEmbedding

logger = logging.getLogger("apps.indexing")


@shared_task(bind=True, max_retries=3, default_retry_delay=5)
def generate_embedding_for_face(
    self,
    face_id: str,
    force: bool = False,
    model_name: str | None = None,
    model_version: str | None = None,
) -> str:
    """Generate and persist a normalized 512-D embedding for one DetectedFace."""
    from .services import generate_embedding_for_detected_face

    if not DetectedFace.objects.filter(pk=face_id).exists():
        logger.warning("DetectedFace=%s not found for embedding generation", face_id)
        return "missing"

    try:
        emb = generate_embedding_for_detected_face(
            face_id,
            model_name=model_name,
            model_version=model_version,
            force=force,
        )
        return emb.status
    except Exception as exc:
        FaceEmbedding.objects.filter(
            detected_face_id=face_id,
            model_version=model_version or settings.ARCFACE_MODEL_VERSION,
        ).update(retry_count=F("retry_count") + 1)

        if self.request.retries < self.max_retries:
            countdown = 2 ** (self.request.retries + 1)
            logger.warning(
                "Retrying embedding generation face=%s attempt=%s in %ss",
                face_id,
                self.request.retries + 1,
                countdown,
            )
            raise self.retry(exc=exc, countdown=countdown) from exc
        raise


@shared_task
def generate_embeddings_for_photo(
    photo_id: str,
    force: bool = False,
    model_name: str | None = None,
    model_version: str | None = None,
) -> int:
    """Dispatch embedding generation tasks for all detected faces in a Photo."""
    face_ids = list(
        DetectedFace.objects.filter(photo_id=photo_id).values_list("id", flat=True)
    )
    for face_id in face_ids:
        generate_embedding_for_face.delay(
            str(face_id),
            force=force,
            model_name=model_name,
            model_version=model_version,
        )
    return len(face_ids)


@shared_task
def generate_embeddings_for_batch(
    batch_id: str,
    force: bool = False,
    model_name: str | None = None,
    model_version: str | None = None,
) -> int:
    """Dispatch embedding generation in controlled batches for all faces in an UploadBatch."""
    batch = UploadBatch.objects.filter(pk=batch_id).first()
    if not batch:
        logger.warning("UploadBatch=%s not found for batch embedding generation", batch_id)
        return 0

    chunk_size = int(settings.EMBEDDING_BATCH_SIZE)
    photo_ids = (
        UploadItem.objects.filter(batch=batch, photo__isnull=False)
        .values_list("photo_id", flat=True)
        .distinct()
    )
    face_qs = DetectedFace.objects.filter(photo_id__in=photo_ids).values_list("id", flat=True)

    dispatched = 0
    for face_id in face_qs.iterator(chunk_size=chunk_size):
        generate_embedding_for_face.delay(
            str(face_id),
            force=force,
            model_name=model_name,
            model_version=model_version,
        )
        dispatched += 1

    logger.info(
        "Dispatched %s embedding task(s) for UploadBatch=%s",
        dispatched,
        batch_id,
    )
    return dispatched


@shared_task
def synchronize_faiss_index(model_version: str | None = None) -> dict:
    """Incrementally add all unindexed completed embeddings to the FAISS index."""
    from .faiss_service import FaissIndexService

    service = FaissIndexService()
    return service.synchronize_incremental(model_version=model_version)


@shared_task
def rebuild_faiss_index(model_version: str | None = None) -> dict:
    """Rebuild the FAISS index cleanly from stored embeddings for a model version."""
    from .faiss_service import FaissIndexService

    service = FaissIndexService()
    return service.rebuild_index(model_version=model_version)
