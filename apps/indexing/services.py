"""Core services for generating and persisting normalized face embeddings."""

import logging

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.core.storage import open_private_file
from apps.detection.models import DetectedFace
from apps.detection.services import decode_oriented_bgr_image
from apps.photos.validators import ImageValidationError

from .embedder import InvalidEmbeddingError, get_face_embedder, validate_and_normalize_embedding
from .models import FaceEmbedding

logger = logging.getLogger("apps.indexing")


def generate_embedding_for_detected_face(
    face_id,
    model_name: str | None = None,
    model_version: str | None = None,
    force: bool = False,
    embedder=None,
) -> FaceEmbedding:
    """Compute, validate, normalize, and store a 512-D embedding for a DetectedFace."""
    active_model_name = model_name or settings.ARCFACE_MODEL_NAME
    active_model_version = model_version or settings.ARCFACE_MODEL_VERSION
    expected_dim = int(settings.EMBEDDING_DIMENSION)

    face = DetectedFace.objects.select_related("photo").get(pk=face_id)

    try:
        with transaction.atomic():
            emb, _ = FaceEmbedding.objects.get_or_create(
                detected_face=face,
                model_name=active_model_name,
                model_version=active_model_version,
                defaults={
                    "embedding_dimension": expected_dim,
                    "status": FaceEmbedding.Status.PENDING,
                },
            )
    except IntegrityError:
        emb = FaceEmbedding.objects.get(
            detected_face=face,
            model_name=active_model_name,
            model_version=active_model_version,
        )

    with transaction.atomic():
        emb = FaceEmbedding.objects.select_for_update().get(pk=emb.pk)
        if not force and emb.status == FaceEmbedding.Status.COMPLETED:
            return emb
        emb.status = FaceEmbedding.Status.PROCESSING
        emb.error_message = ""
        emb.save(update_fields=["status", "error_message", "updated_at"])

    if face.face_width <= 0 or face.face_height <= 0:
        emb.status = FaceEmbedding.Status.FAILED
        emb.error_message = "DetectedFace has invalid bounding box dimensions."
        emb.save(update_fields=["status", "error_message", "updated_at"])
        return emb

    try:
        with open_private_file(face.photo.storage_key) as handle:
            raw_bytes = handle.read()

        bgr_image, _, _ = decode_oriented_bgr_image(raw_bytes)
        active_embedder = embedder or get_face_embedder()
        raw_vector = active_embedder.compute_embedding(
            bgr_image,
            face.x1,
            face.y1,
            face.x2,
            face.y2,
            landmarks=face.landmarks,
        )
        normalized = validate_and_normalize_embedding(
            raw_vector,
            expected_dimension=expected_dim,
        )

        with transaction.atomic():
            emb.embedding_dimension = expected_dim
            emb.save_vector(normalized)
            emb.status = FaceEmbedding.Status.COMPLETED
            emb.error_message = ""
            emb.is_indexed = False
            emb.faiss_vector_id = None
            emb.save(
                update_fields=[
                    "embedding_dimension",
                    "embedding_data",
                    "embedding_storage_key",
                    "status",
                    "error_message",
                    "is_indexed",
                    "faiss_vector_id",
                    "updated_at",
                ]
            )

        logger.info(
            "Generated %s-D embedding id=%s face=%s version=%s",
            expected_dim,
            emb.id,
            face.id,
            active_model_version,
        )
        return emb

    except (InvalidEmbeddingError, ImageValidationError) as exc:
        emb.status = FaceEmbedding.Status.FAILED
        emb.error_message = str(exc)
        emb.save(update_fields=["status", "error_message", "updated_at"])
        logger.warning("Embedding skipped/failed face=%s: %s", face.id, exc)
        return emb

    except Exception as exc:
        emb.status = FaceEmbedding.Status.FAILED
        emb.error_message = str(exc)
        emb.save(update_fields=["status", "error_message", "updated_at"])
        logger.exception("Unexpected error generating embedding for face=%s", face.id)
        raise
