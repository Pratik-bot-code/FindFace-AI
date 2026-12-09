"""Thread-safe singleton InsightFace ArcFace embedder with landmark alignment."""

import logging
import threading

import numpy as np
from django.conf import settings

from apps.detection.detector import get_face_detector

logger = logging.getLogger("apps.indexing")


class InvalidEmbeddingError(Exception):
    """Raised when a face is unusable or produces an invalid embedding vector."""


def validate_and_normalize_embedding(
    raw_vector: np.ndarray,
    expected_dimension: int | None = None,
) -> np.ndarray:
    """Validate finiteness, dimension, and non-zero norm, then L2-normalize to float32."""
    expected_dim = expected_dimension or int(settings.EMBEDDING_DIMENSION)
    arr = np.asarray(raw_vector, dtype=np.float32).reshape(-1)
    if arr.shape[0] != expected_dim:
        raise InvalidEmbeddingError(
            f"Expected {expected_dim}-D embedding vector, got {arr.shape[0]}-D."
        )
    if not np.all(np.isfinite(arr)):
        raise InvalidEmbeddingError("Embedding contains NaN or infinite values.")

    norm = float(np.linalg.norm(arr))
    if norm <= 1e-8:
        raise InvalidEmbeddingError("Embedding has zero or near-zero L2 norm.")

    normalized = (arr / norm).astype(np.float32)
    return normalized


def _select_matching_landmarks(
    bgr_image: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
) -> np.ndarray:
    """Fallback landmark extraction using SCRFD on the face region if landmarks are missing."""
    h, w = bgr_image.shape[:2]
    pad_x = max(20, int((x2 - x1) * 0.35))
    pad_y = max(20, int((y2 - y1) * 0.35))
    cx1 = max(0, x1 - pad_x)
    cy1 = max(0, y1 - pad_y)
    cx2 = min(w, x2 + pad_x)
    cy2 = min(h, y2 + pad_y)

    roi = bgr_image[cy1:cy2, cx1:cx2]
    if roi.size == 0:
        raise InvalidEmbeddingError("Face bounding box produced an empty image region.")

    candidates = get_face_detector().detect(roi)
    valid = [c for c in candidates if c.landmarks and len(c.landmarks) == 5]
    if not valid:
        raise InvalidEmbeddingError("Unable to extract 5-point facial landmarks for alignment.")

    best = max(valid, key=lambda c: c.confidence)
    shifted = [[pt[0] + cx1, pt[1] + cy1] for pt in best.landmarks]
    return np.asarray(shifted, dtype=np.float32)


class ArcFaceEmbedder:
    """Singleton wrapper loading only InsightFace's ArcFace recognition module."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rec_model = None

    def _resolve_providers_and_ctx(self) -> tuple[list[str], int]:
        import onnxruntime as ort

        available = set(ort.get_available_providers())
        configured = list(settings.FACE_DETECTION_PROVIDERS)
        selected = [p for p in configured if p in available]
        if not selected:
            selected = ["CPUExecutionProvider"]
        ctx_id = 0 if "CUDAExecutionProvider" in selected else -1
        return selected, ctx_id

    def _ensure_loaded(self) -> None:
        if self._rec_model is not None:
            return
        with self._lock:
            if self._rec_model is not None:
                return
            from insightface.app import FaceAnalysis

            model_root = settings.INSIGHTFACE_MODEL_ROOT
            model_root.mkdir(parents=True, exist_ok=True)
            providers, ctx_id = self._resolve_providers_and_ctx()

            logger.info(
                "Loading InsightFace ArcFace recognition model=%s root=%s providers=%s",
                settings.ARCFACE_MODEL_NAME,
                model_root,
                providers,
            )
            app = FaceAnalysis(
                name=settings.ARCFACE_MODEL_NAME,
                root=str(model_root),
                allowed_modules=["recognition"],
                providers=providers,
            )
            app.prepare(ctx_id=ctx_id)
            rec_model = app.models.get("recognition")
            if rec_model is None:
                raise RuntimeError(
                    "Recognition model not found in InsightFace pack "
                    f"{settings.ARCFACE_MODEL_NAME!r}."
                )
            self._rec_model = rec_model

    def align_face(
        self,
        bgr_image: np.ndarray,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        landmarks: list[list[float]] | None = None,
    ) -> np.ndarray:
        """Align a face to 112x112 canonical coordinates using 5-point landmarks."""
        from insightface.utils import face_align

        if landmarks and len(landmarks) == 5:
            kps = np.asarray(landmarks, dtype=np.float32)
        else:
            kps = _select_matching_landmarks(bgr_image, x1, y1, x2, y2)

        aligned = face_align.norm_crop(bgr_image, landmark=kps, image_size=112)
        if aligned is None or aligned.size == 0:
            raise InvalidEmbeddingError("Landmark alignment produced an empty face image.")
        return aligned

    def compute_embedding(
        self,
        bgr_image: np.ndarray,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        landmarks: list[list[float]] | None = None,
    ) -> np.ndarray:
        """Align face and extract a validated, L2-normalized 512-D float32 embedding."""
        self._ensure_loaded()
        aligned = self.align_face(bgr_image, x1, y1, x2, y2, landmarks=landmarks)
        feat = self._rec_model.get_feat(aligned)
        return validate_and_normalize_embedding(feat)


_embedder_singleton: ArcFaceEmbedder | None = None
_singleton_lock = threading.Lock()


def get_face_embedder() -> ArcFaceEmbedder:
    """Return the process-wide singleton ArcFace embedder."""
    global _embedder_singleton
    if _embedder_singleton is None:
        with _singleton_lock:
            if _embedder_singleton is None:
                _embedder_singleton = ArcFaceEmbedder()
    return _embedder_singleton


def reset_face_embedder() -> None:
    """Reset singleton embedder (used in tests)."""
    global _embedder_singleton
    with _singleton_lock:
        _embedder_singleton = None
