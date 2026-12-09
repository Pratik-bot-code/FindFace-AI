"""Thread-safe singleton InsightFace SCRFD face detector."""

import logging
import threading
from dataclasses import dataclass

import numpy as np
from django.conf import settings

logger = logging.getLogger("apps.detection")


@dataclass(frozen=True)
class DetectionCandidate:
    """Raw face detection output in pixel coordinates."""

    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    landmarks: list[list[float]] | None = None


class SCRFDFaceDetector:
    """Singleton wrapper loading only InsightFace's SCRFD detection module."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._app = None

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
        if self._app is not None:
            return
        with self._lock:
            if self._app is not None:
                return
            from insightface.app import FaceAnalysis

            model_root = settings.INSIGHTFACE_MODEL_ROOT
            model_root.mkdir(parents=True, exist_ok=True)
            providers, ctx_id = self._resolve_providers_and_ctx()
            det_size = int(settings.FACE_DETECTION_DET_SIZE)
            det_thresh = float(settings.FACE_DETECTION_CONFIDENCE_THRESHOLD)

            logger.info(
                "Loading InsightFace SCRFD detector model=%s root=%s providers=%s",
                settings.INSIGHTFACE_MODEL_NAME,
                model_root,
                providers,
            )
            app = FaceAnalysis(
                name=settings.INSIGHTFACE_MODEL_NAME,
                root=str(model_root),
                allowed_modules=["detection"],
                providers=providers,
            )
            app.prepare(
                ctx_id=ctx_id,
                det_size=(det_size, det_size),
                det_thresh=det_thresh,
            )
            self._app = app

    def detect(self, bgr_image: np.ndarray) -> list[DetectionCandidate]:
        """Detect all visible faces in a BGR OpenCV image."""
        self._ensure_loaded()
        faces = self._app.get(bgr_image)
        candidates: list[DetectionCandidate] = []
        for face in faces:
            bbox = face.bbox
            landmarks = None
            kps = getattr(face, "kps", None)
            if kps is not None:
                landmarks = [[float(pt[0]), float(pt[1])] for pt in kps]
            candidates.append(
                DetectionCandidate(
                    x1=float(bbox[0]),
                    y1=float(bbox[1]),
                    x2=float(bbox[2]),
                    y2=float(bbox[3]),
                    confidence=float(getattr(face, "det_score", 0.0)),
                    landmarks=landmarks,
                )
            )
        return candidates


_detector_singleton: SCRFDFaceDetector | None = None
_singleton_lock = threading.Lock()


def get_face_detector() -> SCRFDFaceDetector:
    """Return the process-wide singleton SCRFD detector."""
    global _detector_singleton
    if _detector_singleton is None:
        with _singleton_lock:
            if _detector_singleton is None:
                _detector_singleton = SCRFDFaceDetector()
    return _detector_singleton


def reset_face_detector() -> None:
    """Reset singleton detector (used in tests)."""
    global _detector_singleton
    with _singleton_lock:
        _detector_singleton = None
