"""Core services for EXIF-aware face detection, quality scoring, and annotated previews."""

import io
import logging
import time
from datetime import timedelta

import cv2
import numpy as np
from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.core.storage import open_private_file
from apps.events.models import Event
from apps.photos.models import EventPhoto, Photo
from apps.photos.validators import ImageValidationError

from .detector import get_face_detector
from .models import DetectedFace

logger = logging.getLogger("apps.detection")


def decode_oriented_bgr_image(raw_bytes: bytes) -> tuple[np.ndarray, int, int]:
    """Decode raw image bytes with EXIF orientation correction into an OpenCV BGR array."""
    if not raw_bytes:
        raise ImageValidationError("Photograph file is empty.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in settings.ALLOWED_IMAGE_FORMATS:
                raise ImageValidationError(f"Unsupported image format: {fmt or 'unknown'}.")
            img.load()
            oriented = ImageOps.exif_transpose(img).convert("RGB")
            rgb_array = np.asarray(oriented)
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError("Photograph exceeds safe pixel limits.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError("Photograph is corrupted or unreadable.") from exc

    bgr_image = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2BGR)
    height, width = bgr_image.shape[:2]
    if width <= 0 or height <= 0:
        raise ImageValidationError("Photograph has invalid dimensions.")
    return bgr_image, width, height


def compute_face_quality(
    bgr_image: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    confidence: float,
) -> float:
    """Compute a normalized 0.0-1.0 face quality score from sharpness, size, and confidence."""
    roi = bgr_image[y1:y2, x1:x2]
    if roi.size == 0:
        return round(max(0.0, min(1.0, confidence)), 4)

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    sharpness_score = min(1.0, laplacian_var / 150.0)
    size_score = min(1.0, min(x2 - x1, y2 - y1) / 160.0)
    conf_score = max(0.0, min(1.0, float(confidence)))

    combined = (0.45 * conf_score) + (0.30 * size_score) + (0.25 * sharpness_score)
    return round(max(0.0, min(1.0, combined)), 4)


def sync_event_face_counters_for_photo(photo: Photo) -> None:
    """Update Event.total_faces for all events linked to a Photo."""
    event_ids = EventPhoto.objects.filter(photo=photo).values_list("event_id", flat=True)
    for event_id in event_ids:
        total_faces = (
            EventPhoto.objects.filter(event_id=event_id).aggregate(
                total=Sum("photo__face_count")
            )["total"]
            or 0
        )
        Event.objects.filter(pk=event_id).update(
            total_faces=total_faces,
            updated_at=timezone.now(),
        )


def run_face_detection_for_photo(
    photo_id,
    force: bool = False,
    detector=None,
) -> Photo:
    """Run SCRFD face detection on a deduplicated Photo idempotently."""
    with transaction.atomic():
        photo = Photo.objects.select_for_update().get(pk=photo_id)
        if not force and photo.face_detection_status in {
            Photo.FaceDetectionStatus.COMPLETED,
            Photo.FaceDetectionStatus.NO_FACES,
        }:
            return photo
        photo.face_detection_status = Photo.FaceDetectionStatus.PROCESSING
        photo.detection_error = ""
        photo.save(update_fields=["face_detection_status", "detection_error", "updated_at"])

    start_time = time.perf_counter()
    try:
        with open_private_file(photo.storage_key) as handle:
            raw_bytes = handle.read()

        bgr_image, width, height = decode_oriented_bgr_image(raw_bytes)
        active_detector = detector or get_face_detector()
        candidates = active_detector.detect(bgr_image)

        conf_threshold = float(settings.FACE_DETECTION_CONFIDENCE_THRESHOLD)
        min_face_px = int(settings.FACE_DETECTION_MIN_FACE_PX)

        valid_faces = []
        for cand in candidates:
            if cand.confidence < conf_threshold:
                continue
            x1 = max(0, min(width - 1, int(round(cand.x1))))
            y1 = max(0, min(height - 1, int(round(cand.y1))))
            x2 = max(0, min(width, int(round(cand.x2))))
            y2 = max(0, min(height, int(round(cand.y2))))
            face_w = x2 - x1
            face_h = y2 - y1
            if face_w < min_face_px or face_h < min_face_px:
                continue
            valid_faces.append((cand, x1, y1, x2, y2, face_w, face_h))

        valid_faces.sort(key=lambda entry: (-entry[0].confidence, entry[1], entry[2]))

        face_records = []
        for idx, (cand, x1, y1, x2, y2, face_w, face_h) in enumerate(valid_faces, start=1):
            quality = compute_face_quality(bgr_image, x1, y1, x2, y2, cand.confidence)
            face_records.append(
                DetectedFace(
                    photo=photo,
                    face_number=idx,
                    x1=x1,
                    y1=y1,
                    x2=x2,
                    y2=y2,
                    confidence=round(float(cand.confidence), 6),
                    face_width=face_w,
                    face_height=face_h,
                    quality_score=quality,
                    landmarks=cand.landmarks,
                )
            )

        duration_ms = int((time.perf_counter() - start_time) * 1000)

        with transaction.atomic():
            DetectedFace.objects.filter(photo=photo).delete()
            if face_records:
                DetectedFace.objects.bulk_create(face_records)

            photo.oriented_width = width
            photo.oriented_height = height
            if photo.width == 0 or photo.height == 0:
                photo.width = width
                photo.height = height
            photo.face_count = len(face_records)
            photo.face_detection_status = (
                Photo.FaceDetectionStatus.COMPLETED
                if face_records
                else Photo.FaceDetectionStatus.NO_FACES
            )
            photo.detection_duration_ms = duration_ms
            photo.detection_error = ""
            photo.detected_at = timezone.now()
            photo.save(
                update_fields=[
                    "width",
                    "height",
                    "oriented_width",
                    "oriented_height",
                    "face_count",
                    "face_detection_status",
                    "detection_duration_ms",
                    "detection_error",
                    "detected_at",
                    "updated_at",
                ]
            )

        sync_event_face_counters_for_photo(photo)
        logger.info(
            "Face detection finished photo_id=%s status=%s faces=%s duration_ms=%s",
            photo.id,
            photo.face_detection_status,
            photo.face_count,
            duration_ms,
        )
        return photo

    except ImageValidationError as exc:
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        with transaction.atomic():
            DetectedFace.objects.filter(photo=photo).delete()
            photo.face_count = 0
            photo.face_detection_status = Photo.FaceDetectionStatus.FAILED
            photo.detection_duration_ms = duration_ms
            photo.detection_error = str(exc)
            photo.save(
                update_fields=[
                    "face_count",
                    "face_detection_status",
                    "detection_duration_ms",
                    "detection_error",
                    "updated_at",
                ]
            )
        sync_event_face_counters_for_photo(photo)
        logger.warning("Face detection invalid photo_id=%s error=%s", photo.id, exc)
        return photo

    except Exception as exc:
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        Photo.objects.filter(pk=photo.pk).update(
            face_detection_status=Photo.FaceDetectionStatus.FAILED,
            detection_duration_ms=duration_ms,
            detection_error=str(exc),
            updated_at=timezone.now(),
        )
        logger.exception("Face detection error for photo_id=%s", photo.id)
        raise


def render_annotated_preview_bytes(photo: Photo) -> bytes:
    """Render an in-memory annotated JPEG preview with bounding boxes around detected faces."""
    with open_private_file(photo.storage_key) as handle:
        raw_bytes = handle.read()

    bgr_image, width, height = decode_oriented_bgr_image(raw_bytes)
    faces = list(photo.detected_faces.order_by("face_number"))
    line_thickness = max(2, int(round(max(width, height) / 400)))
    font_scale = max(0.5, min(1.2, max(width, height) / 1400))

    for face in faces:
        cv2.rectangle(
            bgr_image,
            (face.x1, face.y1),
            (face.x2, face.y2),
            (34, 197, 94),
            line_thickness,
        )
        label = f"#{face.face_number} ({face.confidence:.2f})"
        label_y = max(20, face.y1 - 8)
        cv2.putText(
            bgr_image,
            label,
            (face.x1, label_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (34, 197, 94),
            max(1, line_thickness - 1),
            cv2.LINE_AA,
        )

    ok, encoded = cv2.imencode(".jpg", bgr_image, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        raise RuntimeError("Failed to encode annotated preview image.")
    return encoded.tobytes()


def recover_stale_detections(stale_minutes: int | None = None) -> int:
    """Reset interrupted PROCESSING detections older than stale_minutes back to PENDING."""
    minutes = stale_minutes or settings.FACE_DETECTION_STALE_MINUTES
    cutoff = timezone.now() - timedelta(minutes=minutes)
    updated = Photo.objects.filter(
        face_detection_status=Photo.FaceDetectionStatus.PROCESSING,
        updated_at__lt=cutoff,
    ).update(
        face_detection_status=Photo.FaceDetectionStatus.PENDING,
        updated_at=timezone.now(),
    )
    if updated:
        logger.info("Recovered %s stale face detection job(s)", updated)
    return updated
