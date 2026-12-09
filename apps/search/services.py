"""Selfie validation, quality checks, ArcFace embedding, and authorized FAISS matching."""

import logging
from datetime import timedelta

import cv2
import numpy as np
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.audit import log_audit_event
from apps.core.models import AuditLog
from apps.core.storage import (
    delete_private_file,
    open_private_file,
    save_private_bytes_overwrite,
)
from apps.detection.detector import get_face_detector
from apps.detection.services import decode_oriented_bgr_image
from apps.events.models import Event
from apps.indexing.embedder import (
    InvalidEmbeddingError,
    get_face_embedder,
    validate_and_normalize_embedding,
)
from apps.indexing.faiss_service import FaissIndexService
from apps.indexing.models import FaceEmbedding
from apps.photos.models import EventPhoto
from apps.photos.validators import ImageValidationError, validate_image_bytes

from .models import FaceSearchMatch, FaceSearchRequest

logger = logging.getLogger("apps.search")


class SelfieValidationError(Exception):
    """Raised when a customer selfie fails image, face count, or quality validation."""


def validate_and_extract_selfie_embedding(
    raw_bytes: bytes,
    detector=None,
    embedder=None,
) -> np.ndarray:
    """Validate selfie content, ensure 1 clear face, check quality, and compute 512-D vector."""
    try:
        validate_image_bytes(raw_bytes, max_size_bytes=settings.SELFIE_MAX_UPLOAD_BYTES)
        bgr_image, width, height = decode_oriented_bgr_image(raw_bytes)
    except ImageValidationError as exc:
        raise SelfieValidationError(str(exc)) from exc

    active_detector = detector or get_face_detector()
    candidates = active_detector.detect(bgr_image)
    conf_thresh = float(settings.FACE_DETECTION_CONFIDENCE_THRESHOLD)
    valid_faces = [c for c in candidates if c.confidence >= conf_thresh]

    if not valid_faces:
        raise SelfieValidationError(
            "No face could be detected in your selfie. Please use a clear, front-facing photo."
        )
    if len(valid_faces) > 1:
        raise SelfieValidationError(
            "Multiple faces were detected in your selfie. "
            "Please upload a clearer photo with only your face."
        )

    face = valid_faces[0]
    x1 = max(0, min(width - 1, int(round(face.x1))))
    y1 = max(0, min(height - 1, int(round(face.y1))))
    x2 = max(0, min(width, int(round(face.x2))))
    y2 = max(0, min(height, int(round(face.y2))))
    face_w = x2 - x1
    face_h = y2 - y1

    min_face_px = int(settings.SELFIE_MIN_FACE_PX)
    if face_w < min_face_px or face_h < min_face_px:
        raise SelfieValidationError(
            "Your face appears too small in the frame. Please move closer to the camera."
        )

    roi = bgr_image[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if blur_var < float(settings.SELFIE_MIN_BLUR_LAPLACIAN):
        raise SelfieValidationError(
            "The selfie is too blurry for reliable matching. Please capture a sharper photo."
        )

    brightness = float(np.mean(gray))
    if brightness < float(settings.SELFIE_MIN_BRIGHTNESS):
        raise SelfieValidationError(
            "The selfie is too dark. Please try again in better lighting."
        )
    if brightness > float(settings.SELFIE_MAX_BRIGHTNESS):
        raise SelfieValidationError(
            "The selfie is overexposed. Please avoid direct harsh backlight."
        )

    active_embedder = embedder or get_face_embedder()
    try:
        raw_vec = active_embedder.compute_embedding(
            bgr_image,
            x1,
            y1,
            x2,
            y2,
            landmarks=face.landmarks,
        )
        return validate_and_normalize_embedding(raw_vec)
    except InvalidEmbeddingError as exc:
        raise SelfieValidationError(f"Could not extract a valid facial signature: {exc}") from exc


def create_face_search_request(
    request,
    raw_selfie_bytes: bytes,
    authorized_events: list[Event],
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


def _cleanup_temp_selfie(search_req: FaceSearchRequest) -> None:
    if search_req.temp_selfie_key:
        delete_private_file(search_req.temp_selfie_key)
        FaceSearchRequest.objects.filter(pk=search_req.pk).update(temp_selfie_key="")
        search_req.temp_selfie_key = ""


def execute_face_search(
    search_id,
    detector=None,
    embedder=None,
    faiss_service=None,
) -> FaceSearchRequest:
    """Process a staged FaceSearchRequest idempotently and clean up the temporary selfie."""
    with transaction.atomic():
        search_req = FaceSearchRequest.objects.select_for_update().get(pk=search_id)
        if search_req.status == FaceSearchRequest.Status.COMPLETED:
            return search_req
        search_req.status = FaceSearchRequest.Status.PROCESSING
        search_req.error_message = ""
        search_req.save(update_fields=["status", "error_message", "updated_at"])

    try:
        if not search_req.consent_granted:
            raise SelfieValidationError("Biometric consent was not granted.")
        if not search_req.temp_selfie_key:
            raise SelfieValidationError("Temporary selfie payload is missing or expired.")

        with open_private_file(search_req.temp_selfie_key) as handle:
            raw_bytes = handle.read()

        query_vec = validate_and_extract_selfie_embedding(
            raw_bytes,
            detector=detector,
            embedder=embedder,
        )

        service = faiss_service or FaissIndexService()
        stats = service.get_stats(model_version=search_req.model_version)
        if not stats["persisted_on_disk"] or stats["vector_count"] == 0:
            matches_to_create = []
        else:
            candidates = service.search(
                query_vec,
                model_version=search_req.model_version,
                top_k=int(settings.FACE_SEARCH_TOP_K),
            )
            threshold = float(search_req.similarity_threshold)
            filtered = [c for c in candidates if c["similarity"] >= threshold]
            embedding_ids = [c["embedding_id"] for c in filtered]
            score_by_emb_id = {c["embedding_id"]: c["similarity"] for c in filtered}

            embeddings = (
                FaceEmbedding.objects.filter(
                    id__in=embedding_ids,
                    model_version=search_req.model_version,
                    status=FaceEmbedding.Status.COMPLETED,
                )
                .select_related("detected_face", "detected_face__photo")
            )

            emb_map = {str(e.id): e for e in embeddings}
            photo_ids = {e.detected_face.photo_id for e in embeddings}

            allowed_event_links = (
                EventPhoto.objects.filter(
                    event_id__in=search_req.authorized_event_ids,
                    event__status=Event.Status.ACTIVE,
                    event__allow_customer_search=True,
                    photo_id__in=photo_ids,
                )
                .select_related("event", "photo")
            )
            links_by_photo: dict = {}
            for ep in allowed_event_links:
                links_by_photo.setdefault(ep.photo_id, []).append(ep)

            # Deduplicate per (event_id, photo_id), keeping highest similarity face
            best_per_event_photo: dict[tuple, tuple[EventPhoto, object, float]] = {}
            for emb_id in embedding_ids:
                emb = emb_map.get(emb_id)
                if not emb:
                    continue
                sim = score_by_emb_id[emb_id]
                face = emb.detected_face
                for ep in links_by_photo.get(face.photo_id, []):
                    key = (ep.event_id, ep.photo_id)
                    existing = best_per_event_photo.get(key)
                    if existing is None or sim > existing[2]:
                        best_per_event_photo[key] = (ep, face, sim)

            sorted_hits = sorted(
                best_per_event_photo.values(),
                key=lambda item: item[2],
                reverse=True,
            )
            matches_to_create = [
                FaceSearchMatch(
                    search_request=search_req,
                    event=ep.event,
                    photo=ep.photo,
                    event_photo=ep,
                    matched_face=face,
                    similarity_score=round(float(sim), 6),
                    rank=idx,
                )
                for idx, (ep, face, sim) in enumerate(sorted_hits, start=1)
            ]

        with transaction.atomic():
            FaceSearchMatch.objects.filter(search_request=search_req).delete()
            if matches_to_create:
                FaceSearchMatch.objects.bulk_create(matches_to_create)
            search_req.status = FaceSearchRequest.Status.COMPLETED
            search_req.result_count = len(matches_to_create)
            search_req.error_message = ""
            search_req.completed_at = timezone.now()
            search_req.save(
                update_fields=[
                    "status",
                    "result_count",
                    "error_message",
                    "completed_at",
                    "updated_at",
                ]
            )

        _cleanup_temp_selfie(search_req)
        logger.info(
            "FaceSearchRequest=%s completed matches=%s",
            search_req.id,
            search_req.result_count,
        )
        return search_req

    except SelfieValidationError as exc:
        search_req.status = FaceSearchRequest.Status.FAILED
        search_req.error_message = str(exc)
        search_req.completed_at = timezone.now()
        search_req.save(
            update_fields=["status", "error_message", "completed_at", "updated_at"]
        )
        _cleanup_temp_selfie(search_req)
        logger.warning("FaceSearchRequest=%s validation failed: %s", search_req.id, exc)
        return search_req

    except Exception as exc:
        search_req.status = FaceSearchRequest.Status.FAILED
        search_req.error_message = str(exc)
        search_req.save(update_fields=["status", "error_message", "updated_at"])
        logger.exception("FaceSearchRequest=%s unexpected error", search_req.id)
        raise


def cleanup_expired_selfies() -> int:
    """Delete expired or finished temporary selfie files from private storage."""
    now = timezone.now()
    qs = FaceSearchRequest.objects.exclude(temp_selfie_key="").filter(
        expires_at__lte=now
    )
    cleaned = 0
    for req in qs.iterator(chunk_size=100):
        _cleanup_temp_selfie(req)
        cleaned += 1
    if cleaned:
        logger.info("Cleaned %s expired temporary selfie file(s)", cleaned)
    return cleaned
